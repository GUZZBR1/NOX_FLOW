from __future__ import annotations

import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pytest

from noxflow.application.media import MediaResult, MediaResultState, MediaService
from noxflow.application.music import (
    MusicService,
    SongDownloadResult,
    SongRequest,
    SongStatus,
)
from noxflow.domain.errors import ValidationError
from noxflow.domain.media import (
    MediaError,
    MediaErrorCode,
    MediaMetadata,
    MP3Bitrate,
    MP3Profile,
)
from noxflow.domain.music import SongCandidate
from noxflow.domain.video import (
    Availability,
    LiveStatus,
    VideoMetadata,
    VideoUrl,
)
from noxflow.ports.media_storage import MediaArtifactType

LIVE = "AAAAAAAAAAA"
OFFICIAL = "BBBBBBBBBBB"
THIRD = "CCCCCCCCCCC"
FOURTH = "DDDDDDDDDDD"
FIFTH = "EEEEEEEEEEE"

Outcome = MediaResult | MediaError
Script = Callable[[MediaMetadata], Outcome]


class FakeSearch:
    def __init__(self, candidates: tuple[SongCandidate, ...]) -> None:
        self.candidates = candidates
        self.calls: list[tuple[str, int]] = []

    def search(self, query: str, *, limit: int) -> tuple[SongCandidate, ...]:
        self.calls.append((query, limit))
        return self.candidates[:limit]


class FakeMedia:
    def __init__(self, script: Script, media_calls: list[MediaMetadata]) -> None:
        self._script = script
        self._media_calls = media_calls
        self.profiles: list[MP3Profile] = []
        self.cancelled = False

    def prepare(self) -> None:
        return None

    def cancel(self) -> None:
        self.cancelled = True

    def generate_mp3(
        self,
        metadata: MediaMetadata,
        profile: MP3Profile,
        *,
        formats: object = None,
        is_cancelled: Callable[[], bool] | None = None,
        on_progress: object = None,
    ) -> MediaResult:
        self._media_calls.append(metadata)
        self.profiles.append(profile)
        outcome = self._script(metadata)
        if isinstance(outcome, MediaError):
            raise outcome
        return outcome


class FakeAnalyzer:
    def __init__(self, metadata: VideoMetadata) -> None:
        self.metadata = metadata
        self.urls: list[VideoUrl] = []

    def prepare(self) -> None:
        return None

    def extract(self, url: VideoUrl) -> VideoMetadata:
        self.urls.append(url)
        return self.metadata

    def cancel(self) -> None:
        return None


def _candidate(video_id: str, title: str, *, channel: str, position: int) -> SongCandidate:
    return SongCandidate(
        video_id=video_id,
        title=title,
        channel=channel,
        duration_seconds=240,
        position=position,
    )


def _completed(metadata: MediaMetadata, relative: str = "Canal/Audio/faixa.mp3") -> MediaResult:
    return MediaResult(
        metadata,
        MediaArtifactType.AUDIO,
        MediaResultState.COMPLETED,
        Path(relative),
    )


def _error(code: MediaErrorCode) -> MediaError:
    return MediaError(code, f"falha {code.value}")


CANDIDATES = (
    _candidate(LIVE, "Queen - Bohemian Rhapsody (Live Aid)", channel="Live Aid", position=0),
    _candidate(
        OFFICIAL,
        "Queen - Bohemian Rhapsody (Official Video)",
        channel="Queen Official",
        position=1,
    ),
    _candidate(THIRD, "Queen Bohemian Rhapsody cover", channel="Fan", position=2),
    _candidate(FOURTH, "Bohemian Rhapsody", channel="Other", position=3),
    _candidate(FIFTH, "Bohemian Rhapsody mix", channel="Mix", position=4),
)


def _service(
    script: Script,
    *,
    candidates: tuple[SongCandidate, ...] = CANDIDATES,
    analyzer: FakeAnalyzer | None = None,
) -> tuple[MusicService, FakeSearch, list[MediaMetadata], list[FakeMedia], list[tuple[str, str]]]:
    search = FakeSearch(candidates)
    media_calls: list[MediaMetadata] = []
    media_instances: list[FakeMedia] = []
    registered: list[tuple[str, str]] = []

    def media_factory() -> MediaService:
        media = FakeMedia(script, media_calls)
        media_instances.append(media)
        return cast(MediaService, media)

    fake_analyzer = analyzer or FakeAnalyzer(
        VideoMetadata(video_id=OFFICIAL, title="Título", availability=Availability.PUBLIC),
    )
    service = MusicService(
        search,
        media_factory,
        register_video=lambda video_id, title: registered.append((video_id, title)),
        analyzer_factory=lambda: fake_analyzer,
    )
    return service, search, media_calls, media_instances, registered


def test_download_uses_best_ranked_candidate_at_320_with_cover_and_tags() -> None:
    service, _, media_calls, media_instances, registered = _service(
        lambda metadata: _completed(metadata),
    )

    result = service.download(SongRequest(query="Queen Bohemian Rhapsody"))

    assert result.status is SongStatus.COMPLETED
    assert result.video_id == OFFICIAL
    assert result.bitrate_kbps == 320
    assert result.relative_path == Path("Canal/Audio/faixa.mp3")
    assert result.attempts == ()
    assert result.score is not None
    assert "versão oficial" in result.reasons
    assert len(media_calls) == 1
    profile = media_instances[0].profiles[0]
    assert profile.bitrate is MP3Bitrate.KBPS_320
    assert profile.embed_metadata and profile.embed_thumbnail
    assert registered == [(OFFICIAL, "Queen - Bohemian Rhapsody (Official Video)")]


def test_recoverable_failure_falls_back_to_next_candidate() -> None:
    def script(metadata: MediaMetadata) -> Outcome:
        if metadata.video_id == OFFICIAL:
            return _error(MediaErrorCode.DOWNLOAD_FAILED)
        return _completed(metadata)

    service, _, media_calls, _, _ = _service(script)
    result = service.download(SongRequest(query="Queen Bohemian Rhapsody", attempts=3))

    assert result.status is SongStatus.COMPLETED
    assert result.video_id == LIVE
    assert [attempt.video_id for attempt in result.attempts] == [OFFICIAL]
    assert result.attempts[0].error_code == "download_failed"
    assert [metadata.video_id for metadata in media_calls] == [OFFICIAL, LIVE]


def test_environment_failure_stops_without_trying_other_videos() -> None:
    service, _, media_calls, _, _ = _service(
        lambda metadata: _error(MediaErrorCode.FFMPEG_UNAVAILABLE),
    )
    result = service.download(SongRequest(query="Queen Bohemian Rhapsody", attempts=3))

    assert result.status is SongStatus.FAILED
    assert result.message == "falha ffmpeg_unavailable"
    assert len(media_calls) == 1
    assert len(result.attempts) == 1


def test_attempts_limit_is_respected_and_search_fetches_a_small_pool() -> None:
    service, search, media_calls, _, _ = _service(
        lambda metadata: _error(MediaErrorCode.MEDIA_INVALID),
    )
    result = service.download(SongRequest(query="Queen Bohemian Rhapsody", attempts=2))

    assert result.status is SongStatus.FAILED
    assert result.message == "Nenhum dos candidatos pôde ser baixado."
    assert len(media_calls) == 2
    assert len(result.attempts) == 2
    assert search.calls[-1] == ("Queen Bohemian Rhapsody", 6)


def test_duplicate_is_reported_without_claiming_a_new_download() -> None:
    def script(metadata: MediaMetadata) -> Outcome:
        return MediaResult(
            metadata,
            MediaArtifactType.AUDIO,
            MediaResultState.DUPLICATE,
            Path("Canal/Audio/existente.mp3"),
        )

    service, _, _, _, _ = _service(script)
    result = service.download(SongRequest(query="Queen Bohemian Rhapsody"))

    assert result.status is SongStatus.DUPLICATE
    assert "nenhum download foi feito" in result.message
    assert result.relative_path == Path("Canal/Audio/existente.mp3")


def test_cancelled_media_result_is_reported_as_cancelled() -> None:
    service: MusicService | None = None

    def script(metadata: MediaMetadata) -> Outcome:
        assert service is not None
        service.cancel()
        return MediaResult(metadata, MediaArtifactType.AUDIO, MediaResultState.CANCELLED)

    service, _, _, _, _ = _service(script)
    result = service.download(SongRequest(query="Queen Bohemian Rhapsody"))

    assert result.status is SongStatus.CANCELLED


def test_no_search_results_fail_cleanly() -> None:
    service, _, media_calls, _, _ = _service(
        lambda metadata: _completed(metadata),
        candidates=(),
    )
    result = service.download(SongRequest(query="música inexistente"))

    assert result.status is SongStatus.FAILED
    assert result.message == "Nenhum resultado encontrado para a busca."
    assert media_calls == []


def test_url_download_resolves_single_video_without_searching() -> None:
    analyzer = FakeAnalyzer(
        VideoMetadata(
            video_id=OFFICIAL,
            title="Vídeo direto",
            channel="Canal",
            duration_seconds=180,
            availability=Availability.PUBLIC,
            live_status=LiveStatus.NONE,
        ),
    )
    service, search, media_calls, _, _ = _service(
        lambda metadata: _completed(metadata),
        analyzer=analyzer,
    )
    result: SongDownloadResult = service.download(
        SongRequest(url=f"https://www.youtube.com/watch?v={OFFICIAL}"),
    )

    assert result.status is SongStatus.COMPLETED
    assert result.video_id == OFFICIAL
    assert result.score is None
    assert search.calls == []
    assert analyzer.urls[0].video_id == OFFICIAL
    assert media_calls[0].source_url == f"https://www.youtube.com/watch?v={OFFICIAL}"


def test_url_download_rejects_playlists() -> None:
    service, _, media_calls, _, _ = _service(lambda metadata: _completed(metadata))
    with pytest.raises(ValidationError):
        service.download(SongRequest(url="https://www.youtube.com/playlist?list=PLtest123abc"))
    assert media_calls == []


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"query": "a", "url": "https://www.youtube.com/watch?v=AAAAAAAAAAA"},
        {"query": "a", "attempts": 0},
        {"query": "a", "attempts": 6},
        {"query": "a", "attempts": True},
        {"query": "a", "bitrate": 999},
        {"query": "   "},
    ],
)
def test_song_request_rejects_invalid_input(kwargs: dict[str, object]) -> None:
    with pytest.raises((ValidationError, TypeError)):
        SongRequest(**kwargs)  # type: ignore[arg-type]


def test_search_validates_limit_and_query() -> None:
    service, _, _, _, _ = _service(lambda metadata: _completed(metadata))
    with pytest.raises(ValidationError):
        service.search("Queen", limit=0)
    with pytest.raises(ValidationError):
        service.search("", limit=3)


def test_search_returns_ranked_results_capped_by_limit() -> None:
    service, _, _, _, _ = _service(lambda metadata: _completed(metadata))
    ranked = service.search("Queen Bohemian Rhapsody", limit=2)
    assert len(ranked) == 2
    assert ranked[0].candidate.video_id == OFFICIAL
    assert ranked[0].score >= ranked[1].score


class _BlockingMedia:
    """Waits until released, then honours the cancellation probe like a real MediaService."""

    def __init__(self, started: threading.Event, release: threading.Event) -> None:
        self._started = started
        self._release = release

    def prepare(self) -> None:
        return None

    def cancel(self) -> None:
        return None

    def generate_mp3(
        self,
        metadata: MediaMetadata,
        profile: MP3Profile,
        *,
        formats: object = None,
        is_cancelled: Callable[[], bool] | None = None,
        on_progress: object = None,
    ) -> MediaResult:
        self._started.set()
        self._release.wait(5)
        if is_cancelled is not None and is_cancelled():
            return MediaResult(metadata, MediaArtifactType.AUDIO, MediaResultState.CANCELLED)
        return _completed(metadata)


def test_cancel_stops_only_the_download_in_flight() -> None:
    started = threading.Event()
    release = threading.Event()
    service = MusicService(
        FakeSearch(CANDIDATES),
        lambda: cast(MediaService, _BlockingMedia(started, release)),
        register_video=lambda video_id, title: None,
        analyzer_factory=lambda: FakeAnalyzer(
            VideoMetadata(video_id=OFFICIAL, title="Título", availability=Availability.PUBLIC),
        ),
    )
    request = SongRequest(query="Queen Bohemian Rhapsody", attempts=1)
    outcomes: list[SongDownloadResult] = []
    worker = threading.Thread(target=lambda: outcomes.append(service.download(request)))
    worker.start()
    assert started.wait(5)

    service.cancel()
    release.set()
    worker.join(5)

    assert outcomes[0].status is SongStatus.CANCELLED
    later = service.download(request)
    assert later.status is SongStatus.COMPLETED


def test_same_song_requests_never_download_concurrently() -> None:
    active = 0
    peak = 0
    guard = threading.Lock()

    def script(metadata: MediaMetadata) -> Outcome:
        nonlocal active, peak
        with guard:
            active += 1
            peak = max(peak, active)
        time.sleep(0.05)
        with guard:
            active -= 1
        return _completed(metadata)

    service, _, _, _, _ = _service(script)
    request = SongRequest(query="Queen Bohemian Rhapsody", attempts=1)
    outcomes: list[SongDownloadResult] = []
    workers = [
        threading.Thread(target=lambda: outcomes.append(service.download(request)))
        for _ in range(2)
    ]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(5)

    assert peak == 1
    assert [outcome.status for outcome in outcomes] == [SongStatus.COMPLETED] * 2

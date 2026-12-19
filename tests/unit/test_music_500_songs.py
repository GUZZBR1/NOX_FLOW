"""Teste de carga do módulo de música com 500 músicas sintéticas.

Nenhum YouTube, yt-dlp ou FFmpeg é usado: busca e mídia são falsas e determinísticas. O objetivo é
exercitar o fluxo completo (ranking, fallback, duplicados, falhas, concorrência e o protocolo MCP)
com volume realista de pedidos.
"""

from __future__ import annotations

import io
import json
import threading
import time
from collections import Counter
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, cast

from noxflow.ai.mcp import McpServer
from noxflow.ai.tools import build_tools
from noxflow.application.media import MediaResult, MediaResultState, MediaService
from noxflow.application.music import MusicService, SongDownloadResult, SongRequest, SongStatus
from noxflow.domain.media import MediaError, MediaErrorCode, MediaMetadata, MP3Bitrate, MP3Profile
from noxflow.domain.music import SongCandidate, rank_song_candidates
from noxflow.domain.video import VideoMetadata
from noxflow.ports.media_storage import MediaArtifactType

SONGS = 500
CANDIDATES_PER_SONG = 3
RESULTS_ROOT = Path("/nao/existe/NoxFlow")

# Expected outcome of the synthetic catalogue, derived from the rules in `_outcome`.
EXPECTED_STATUS = Counter({"completed": 460, "duplicate": 25, "failed": 15})
EXPECTED_MEDIA_ATTEMPTS = 560
# Counted per media attempt: 5 songs x 3 broken candidates = 15 media_invalid, 50 recovered
# download_failed on the top candidate, and 10 environment failures that stop immediately.
EXPECTED_FAILURE_CODES = Counter(
    {"download_failed": 50, "ffmpeg_unavailable": 10, "media_invalid": 15}
)


def _video_id(song: int, position: int) -> str:
    # 'V' + 10 digits = 11 characters, the YouTube-shaped id the domain accepts.
    return f"V{song * CANDIDATES_PER_SONG + position:010d}"


def _decode(video_id: str) -> tuple[int, int]:
    number = int(video_id[1:])
    return number // CANDIDATES_PER_SONG, number % CANDIDATES_PER_SONG


def _catalogue() -> dict[str, tuple[SongCandidate, ...]]:
    catalogue: dict[str, tuple[SongCandidate, ...]] = {}
    for song in range(SONGS):
        artist = f"Artista {song:03d}"
        title = f"Musica {song:03d}"
        catalogue[f"{artist} {title}"] = (
            SongCandidate(
                video_id=_video_id(song, 0),
                title=f"{artist} - {title} (Official Audio)",
                channel=f"{artist} - Topic",
                duration_seconds=200.0,
                position=0,
            ),
            SongCandidate(
                video_id=_video_id(song, 1),
                title=f"{artist} {title} Live Concert",
                channel="Fan Club",
                duration_seconds=400.0,
                position=1,
            ),
            SongCandidate(
                video_id=_video_id(song, 2),
                title=f"{title} Karaoke",
                channel="Karaoke Hits",
                duration_seconds=210.0,
                position=2,
            ),
        )
    return catalogue


class FakeSearch:
    def __init__(self, catalogue: dict[str, tuple[SongCandidate, ...]]) -> None:
        self._catalogue = catalogue

    def search(self, query: str, *, limit: int) -> tuple[SongCandidate, ...]:
        return self._catalogue[query][:limit]


def _outcome(metadata: MediaMetadata) -> MediaResult | MediaError:
    song, position = _decode(metadata.video_id)
    relative = Path(f"Artista {song:03d}") / "Audio" / f"Musica {song:03d}.mp3"
    if song % 100 == 99:
        # Every candidate of these songs is broken: three attempts, then failure.
        return MediaError(MediaErrorCode.MEDIA_INVALID, "mídia inválida")
    if song % 50 == 7 and position == 0:
        # Environment-level failure: the pipeline must stop instead of trying other videos.
        return MediaError(MediaErrorCode.FFMPEG_UNAVAILABLE, "ffmpeg indisponível")
    if song % 20 == 3 and position == 0:
        return MediaResult(metadata, MediaArtifactType.AUDIO, MediaResultState.DUPLICATE, relative)
    if song % 10 == 0 and position == 0:
        # Video-specific failure: the next candidate must be used.
        return MediaError(MediaErrorCode.DOWNLOAD_FAILED, "falha no vídeo")
    return MediaResult(metadata, MediaArtifactType.AUDIO, MediaResultState.COMPLETED, relative)


class FakeMedia:
    def __init__(self, ledger: _Ledger) -> None:
        self._ledger = ledger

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
        self._ledger.record_attempt(metadata, profile)
        outcome = _outcome(metadata)
        if isinstance(outcome, MediaError):
            self._ledger.record_failure(outcome.code)
            raise outcome
        return outcome


class _Ledger:
    """Thread-safe record of everything the fake adapters were asked to do."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.media_attempts = 0
        self.registered: list[tuple[str, str]] = []
        self.profiles: Counter[int] = Counter()
        self.failures: Counter[str] = Counter()

    def record_attempt(self, metadata: MediaMetadata, profile: MP3Profile) -> None:
        with self._lock:
            self.media_attempts += 1
            self.profiles[int(profile.bitrate)] += 1

    def record_failure(self, code: MediaErrorCode) -> None:
        with self._lock:
            self.failures[code.value] += 1

    def register(self, video_id: str, title: str) -> None:
        with self._lock:
            self.registered.append((video_id, title))


def _service(ledger: _Ledger) -> MusicService:
    def media_factory() -> MediaService:
        return cast(MediaService, FakeMedia(ledger))

    return MusicService(
        FakeSearch(_catalogue()),
        media_factory,
        register_video=ledger.register,
        analyzer_factory=lambda: cast(Any, _NoAnalyzer()),
    )


class _NoAnalyzer:
    def prepare(self) -> None:
        return None

    def extract(self, url: object) -> VideoMetadata:
        raise AssertionError("o caminho por URL não deve ser usado na carga de busca")

    def cancel(self) -> None:
        return None


def _requests() -> list[SongRequest]:
    return [
        SongRequest(query=query, bitrate=MP3Bitrate.KBPS_320, attempts=3) for query in _catalogue()
    ]


def _tally(results: Iterable[SongDownloadResult]) -> Counter[str]:
    return Counter(result.status.value for result in results)


def test_ranking_puts_official_topic_upload_first_for_every_song() -> None:
    catalogue = _catalogue()
    started = time.perf_counter()
    for song, (query, candidates) in enumerate(catalogue.items()):
        ranked = rank_song_candidates(query, candidates)
        assert ranked[0].candidate.video_id == _video_id(song, 0)
        assert [item.candidate.position for item in ranked] == [0, 1, 2]
    elapsed = time.perf_counter() - started
    assert elapsed < 10, f"ranking de {SONGS} buscas levou {elapsed:.2f}s"


def test_500_downloads_yield_expected_outcomes_and_attempts() -> None:
    ledger = _Ledger()
    service = _service(ledger)

    results = [service.download(request) for request in _requests()]

    assert len(results) == SONGS
    assert _tally(results) == EXPECTED_STATUS
    assert ledger.media_attempts == EXPECTED_MEDIA_ATTEMPTS
    assert ledger.failures == EXPECTED_FAILURE_CODES
    # One registration per media attempt, so the video row always exists before media runs.
    assert len(ledger.registered) == EXPECTED_MEDIA_ATTEMPTS
    assert set(ledger.profiles) == {320}

    fallback = [r for r in results if r.status is SongStatus.COMPLETED and r.attempts]
    assert len(fallback) == 50
    assert all(r.attempts[0].error_code == "download_failed" for r in fallback)
    assert all(r.bitrate_kbps == 320 for r in results if r.status is not SongStatus.FAILED)


def test_500_downloads_in_parallel_keep_the_same_outcomes() -> None:
    ledger = _Ledger()
    service = _service(ledger)
    requests = _requests()

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(service.download, requests))

    assert _tally(results) == EXPECTED_STATUS
    assert ledger.media_attempts == EXPECTED_MEDIA_ATTEMPTS
    assert ledger.failures == EXPECTED_FAILURE_CODES


def test_500_tool_calls_through_the_mcp_server_all_get_one_answer() -> None:
    ledger = _Ledger()
    tools = build_tools(_service(ledger), RESULTS_ROOT)
    server = McpServer(tools, name="noxflow", version="test", instructions="teste")

    lines = [
        json.dumps({"jsonrpc": "2.0", "id": 0, "method": "initialize", "params": {}}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
    ]
    for index, query in enumerate(_catalogue(), start=1):
        lines.append(
            json.dumps(
                {
                    "jsonrpc": "2.0",
                    "id": index,
                    "method": "tools/call",
                    "params": {
                        "name": "download_song",
                        "arguments": {"query": query, "bitrate": 320, "attempts": 3},
                    },
                }
            )
        )

    output = io.StringIO()
    server.serve(lines, output, workers=2)
    responses = [json.loads(line) for line in output.getvalue().splitlines()]

    by_id = {response["id"]: response for response in responses}
    assert len(responses) == SONGS + 1
    assert set(by_id) == {0, *range(1, SONGS + 1)}
    assert all("error" not in response for response in responses)

    payloads = [
        json.loads(by_id[index]["result"]["content"][0]["text"]) for index in range(1, SONGS + 1)
    ]
    assert all(by_id[index]["result"]["isError"] is False for index in range(1, SONGS + 1))
    assert Counter(payload["status"] for payload in payloads) == EXPECTED_STATUS
    assert all(
        payload["file_path"] is None or payload["file_path"].startswith(str(RESULTS_ROOT))
        for payload in payloads
    )
    assert ledger.media_attempts == EXPECTED_MEDIA_ATTEMPTS


def test_metadata_of_available_songs_is_passed_through_unchanged() -> None:
    ledger = _Ledger()
    service = _service(ledger)
    query = "Artista 042 Musica 042"

    result = service.download(SongRequest(query=query, attempts=1))

    assert result.status is SongStatus.COMPLETED
    assert result.video_id == _video_id(42, 0)
    assert result.title == "Artista 042 - Musica 042 (Official Audio)"
    assert result.channel == "Artista 042 - Topic"
    assert result.duration_seconds == 200.0
    assert result.source_url == f"https://www.youtube.com/watch?v={_video_id(42, 0)}"
    assert result.relative_path == Path("Artista 042") / "Audio" / "Musica 042.mp3"

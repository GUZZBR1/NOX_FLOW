from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

import pytest

from noxflow.application.transcripts import (
    BatchLanguageMode,
    BatchTranscriptPolicy,
    TranscriptResult,
    TranscriptResultState,
    TranscriptService,
)
from noxflow.domain.errors import PersistenceError
from noxflow.domain.transcript import (
    SubtitleTrack,
    TrackType,
    TranscriptError,
    TranscriptErrorCode,
    TranscriptFormat,
)
from noxflow.ports.transcript import TranscriptSource
from noxflow.ports.transcript_registry import (
    DiscoveredSubtitleTrack,
    TranscriptArtifactKey,
)
from noxflow.ports.transcript_storage import (
    ArtifactInspection,
    ArtifactIntegrityState,
    PublicationResult,
    PublicationState,
)

VIDEO_A = "aaaaaaaaaaa"
VIDEO_B = "bbbbbbbbbbb"
VIDEO_C = "ccccccccccc"
VTT = "WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nOlá, 世界 👋\n"


def _track(
    video_id: str = VIDEO_A,
    language: str = "pt-BR",
    kind: TrackType = TrackType.MANUAL,
) -> SubtitleTrack:
    return SubtitleTrack(
        video_id,
        language,
        "Português (Brasil)" if language.startswith("pt") else "English",
        kind,
        "vtt",
        f"https://www.youtube.com/watch?v={video_id}",
    )


class FakeSource:
    def __init__(self, tracks: dict[str, tuple[SubtitleTrack, ...]]) -> None:
        self.tracks = tracks
        self.prepare_calls = 0
        self.cancel_calls = 0
        self.discover_calls: list[str] = []
        self.obtain_calls: list[SubtitleTrack] = []
        self.on_obtain: Callable[[], None] | None = None

    def prepare(self) -> None:
        self.prepare_calls += 1

    def cancel(self) -> None:
        self.cancel_calls += 1

    def discover(self, video_id: str) -> tuple[SubtitleTrack, ...]:
        self.discover_calls.append(video_id)
        return self.tracks.get(video_id, ())

    def obtain(
        self,
        track: SubtitleTrack,
        *,
        is_cancelled: Callable[[], bool],
    ) -> TranscriptSource:
        self.obtain_calls.append(track)
        if self.on_obtain is not None:
            self.on_obtain()
        if is_cancelled():
            raise TranscriptError(TranscriptErrorCode.CANCELLED, "Operação cancelada.")
        return TranscriptSource("vtt", VTT)


@dataclass
class FakeArtifact:
    status: str
    relative_path: str | None
    size_bytes: int | None


class FakeRegistry:
    def __init__(self) -> None:
        self.artifact: FakeArtifact | None = None
        self.video_calls: list[tuple[str, str | None]] = []
        self.track_calls: list[tuple[str, tuple[DiscoveredSubtitleTrack, ...]]] = []
        self.find_calls: list[TranscriptArtifactKey] = []
        self.missing_calls: list[TranscriptArtifactKey] = []
        self.invalid_calls: list[TranscriptArtifactKey] = []
        self.register_calls: list[tuple[TranscriptArtifactKey, str, int]] = []

    def upsert_video(self, *, external_id: str, title: str | None = None) -> object:
        self.video_calls.append((external_id, title))
        return object()

    def upsert_subtitle_tracks(
        self,
        *,
        video_external_id: str,
        tracks: Sequence[DiscoveredSubtitleTrack],
        mark_others_unavailable: bool = True,
    ) -> tuple[object, ...]:
        assert mark_others_unavailable
        self.track_calls.append((video_external_id, tuple(tracks)))
        return ()

    def find_transcript_artifact(self, key: TranscriptArtifactKey) -> FakeArtifact | None:
        self.find_calls.append(key)
        return self.artifact

    def register_transcript_artifact(
        self,
        key: TranscriptArtifactKey,
        *,
        relative_path: str,
        size_bytes: int,
    ) -> FakeArtifact:
        self.register_calls.append((key, relative_path, size_bytes))
        self.artifact = FakeArtifact("completed", relative_path, size_bytes)
        return self.artifact

    def mark_transcript_artifact_missing(self, key: TranscriptArtifactKey) -> FakeArtifact | None:
        self.missing_calls.append(key)
        self.artifact = FakeArtifact("missing", None, None)
        return self.artifact

    def mark_transcript_artifact_invalid(self, key: TranscriptArtifactKey) -> FakeArtifact | None:
        self.invalid_calls.append(key)
        self.artifact = FakeArtifact("failed", None, None)
        return self.artifact


class FakeStorage:
    def __init__(self) -> None:
        self.inspection = ArtifactInspection(
            ArtifactIntegrityState.MISSING, Path("Transcricoes/missing.srt")
        )
        self.publication = PublicationResult(
            PublicationState.PUBLISHED,
            Path("Transcricoes/pt-BR/Titulo [aaaaaaaaaaa] [manual].srt"),
            48,
        )
        self.inspect_calls: list[tuple[Path, int]] = []
        self.publish_calls: list[tuple[TranscriptArtifactKey, str, str]] = []
        self.cleanup_calls = 0

    def inspect(
        self,
        relative_path: Path,
        *,
        expected_size: int,
        validator: Callable[[str], bool],
    ) -> ArtifactInspection:
        assert validator("1\n00:00:00,000 --> 00:00:01,000\ntexto\n")
        self.inspect_calls.append((relative_path, expected_size))
        return self.inspection

    def publish(
        self,
        key: TranscriptArtifactKey,
        title: str,
        content: str,
        *,
        validator: Callable[[str], bool],
        is_cancelled: Callable[[], bool] | None = None,
    ) -> PublicationResult:
        assert validator(content)
        assert not (is_cancelled and is_cancelled())
        self.publish_calls.append((key, title, content))
        return self.publication

    def cleanup(self) -> None:
        self.cleanup_calls += 1


def _service(
    source: FakeSource, storage: FakeStorage | None = None, registry: FakeRegistry | None = None
) -> tuple[TranscriptService, FakeStorage, FakeRegistry]:
    actual_storage = storage or FakeStorage()
    actual_registry = registry or FakeRegistry()
    return (
        TranscriptService(source, actual_storage, actual_registry),
        actual_storage,
        actual_registry,
    )


def test_prepare_allows_a_new_operation_after_cancellation() -> None:
    source = FakeSource({VIDEO_A: (_track(),)})
    service, storage, _ = _service(source)
    service.cancel()
    service.prepare()

    result = service.generate(_track(), "Título", TranscriptFormat.SRT)

    assert result.state is TranscriptResultState.COMPLETED
    assert source.prepare_calls == 1
    assert source.cancel_calls == 1
    assert storage.cleanup_calls == 1


def test_discovery_persists_bounded_tracks_and_selects_portuguese_manual() -> None:
    tracks = (_track(language="en"), _track(kind=TrackType.AUTOMATIC), _track())
    source = FakeSource({VIDEO_A: tracks})
    service, _, registry = _service(source)

    discovery = service.discover(VIDEO_A, "Título")

    assert discovery.default_track == tracks[2]
    assert registry.video_calls == [(VIDEO_A, "Título")]
    persisted = registry.track_calls[0][1]
    assert [(item.language, item.track_type) for item in persisted] == [
        ("en", "manual"),
        ("pt-BR", "automatic"),
        ("pt-BR", "manual"),
    ]


def test_generation_revalidates_exact_track_and_registers_published_artifact() -> None:
    chosen = _track(kind=TrackType.AUTOMATIC)
    source = FakeSource({VIDEO_A: (chosen, _track())})
    service, storage, registry = _service(source)

    result = service.generate(chosen, "Título", TranscriptFormat.JSON)

    assert result.state is TranscriptResultState.COMPLETED
    assert source.discover_calls == [VIDEO_A]
    assert source.obtain_calls == [chosen]
    key, title, content = storage.publish_calls[0]
    assert (key.track_type, key.transcript_format, key.schema_version) == (
        "automatic",
        "json",
        "transcript_v1",
    )
    assert title == "Título"
    assert "Olá, 世界 👋" in content
    assert registry.register_calls[0][0] == key


def test_intact_completed_artifact_is_duplicate_without_obtaining_source() -> None:
    source = FakeSource({VIDEO_A: (_track(),)})
    storage = FakeStorage()
    storage.inspection = ArtifactInspection(
        ArtifactIntegrityState.DUPLICATE,
        Path("Transcricoes/pt-BR/existing.srt"),
        99,
    )
    registry = FakeRegistry()
    registry.artifact = FakeArtifact("completed", "Transcricoes/pt-BR/existing.srt", 99)
    service, _, _ = _service(source, storage, registry)

    result = service.generate(_track(), "Título", TranscriptFormat.SRT)

    assert result.state is TranscriptResultState.DUPLICATE
    assert result.relative_path == Path("Transcricoes/pt-BR/existing.srt")
    assert source.obtain_calls == []
    assert storage.publish_calls == []


@pytest.mark.parametrize(
    "integrity", [ArtifactIntegrityState.MISSING, ArtifactIntegrityState.INVALID]
)
def test_non_integral_completed_artifact_is_marked_missing_and_regenerated(
    integrity: ArtifactIntegrityState,
) -> None:
    source = FakeSource({VIDEO_A: (_track(),)})
    storage = FakeStorage()
    storage.inspection = ArtifactInspection(integrity, Path("Transcricoes/pt-BR/bad.srt"), 0)
    registry = FakeRegistry()
    registry.artifact = FakeArtifact("completed", "Transcricoes/pt-BR/bad.srt", 100)
    service, _, _ = _service(source, storage, registry)

    result = service.generate(_track(), "Título", TranscriptFormat.SRT)

    assert result.state is TranscriptResultState.COMPLETED
    assert len(registry.invalid_calls) == (1 if integrity is ArtifactIntegrityState.INVALID else 0)
    assert len(registry.missing_calls) == (1 if integrity is ArtifactIntegrityState.MISSING else 0)
    assert len(source.obtain_calls) == 1
    assert len(storage.publish_calls) == 1


def test_disappeared_exact_track_never_falls_back() -> None:
    requested = _track(kind=TrackType.MANUAL)
    source = FakeSource({VIDEO_A: (_track(kind=TrackType.AUTOMATIC),)})
    service, storage, registry = _service(source)

    with pytest.raises(TranscriptError) as captured:
        service.generate(requested, "Título", TranscriptFormat.SRT)

    assert captured.value.code is TranscriptErrorCode.TRACK_UNAVAILABLE
    assert source.obtain_calls == []
    assert storage.publish_calls == []
    assert registry.register_calls == []


def test_cancellation_before_obtain_creates_no_artifact() -> None:
    source = FakeSource({VIDEO_A: (_track(),)})
    service, storage, registry = _service(source)
    service.cancel()

    result = service.generate(_track(), "Título", TranscriptFormat.SRT)

    assert result.state is TranscriptResultState.CANCELLED
    assert source.discover_calls == []
    assert storage.publish_calls == []
    assert registry.register_calls == []


def test_cancellation_after_obtain_creates_no_artifact() -> None:
    source = FakeSource({VIDEO_A: (_track(),)})
    externally_cancelled = False

    def cancel_after_obtain() -> None:
        nonlocal externally_cancelled
        externally_cancelled = True

    source.on_obtain = cancel_after_obtain
    service, storage, registry = _service(source)

    with pytest.raises(TranscriptError) as captured:
        service.generate(
            _track(),
            "Título",
            TranscriptFormat.SRT,
            is_cancelled=lambda: externally_cancelled,
        )

    assert captured.value.code is TranscriptErrorCode.CANCELLED
    assert storage.publish_calls == []
    assert registry.register_calls == []


def test_storage_cancellation_is_returned_without_registry_success() -> None:
    source = FakeSource({VIDEO_A: (_track(),)})
    storage = FakeStorage()
    storage.publication = PublicationResult(PublicationState.CANCELLED)
    service, _, registry = _service(source, storage)

    result = service.generate(_track(), "Título", TranscriptFormat.SRT)

    assert result.state is TranscriptResultState.CANCELLED
    assert registry.register_calls == []


@pytest.mark.parametrize(
    ("cause", "expected"),
    [
        (PermissionError("denied"), TranscriptErrorCode.PERMISSION_DENIED),
        (OSError("unavailable"), TranscriptErrorCode.DESTINATION_UNAVAILABLE),
    ],
)
def test_storage_errors_are_mapped_to_safe_typed_application_errors(
    cause: OSError,
    expected: TranscriptErrorCode,
) -> None:
    class FailingStorage(FakeStorage):
        def publish(
            self,
            key: TranscriptArtifactKey,
            title: str,
            content: str,
            *,
            validator: Callable[[str], bool],
            is_cancelled: Callable[[], bool] | None = None,
        ) -> PublicationResult:
            del key, title, content, validator, is_cancelled
            try:
                raise cause
            except OSError as error:
                raise PersistenceError("internal path must not escape") from error

    service, _, registry = _service(FakeSource({VIDEO_A: (_track(),)}), FailingStorage())

    with pytest.raises(TranscriptError) as captured:
        service.generate(_track(), "Título", TranscriptFormat.SRT)

    assert captured.value.code is expected
    assert "internal path" not in captured.value.user_message
    assert registry.register_calls == []


def test_batch_isolates_no_subtitles_and_language_failure_from_success() -> None:
    source = FakeSource(
        {
            VIDEO_A: (_track(VIDEO_A),),
            VIDEO_B: (),
            VIDEO_C: (_track(VIDEO_C, language="en"),),
        }
    )
    service, _, _ = _service(source)

    results = service.generate_batch(
        ((VIDEO_A, "A"), (VIDEO_B, "B"), (VIDEO_C, "C")),
        BatchTranscriptPolicy(TranscriptFormat.TXT),
    )

    assert [result.state for result in results] == [
        TranscriptResultState.COMPLETED,
        TranscriptResultState.NO_SUBTITLES,
        TranscriptResultState.FAILED,
    ]
    assert results[1].error is not None
    assert results[1].error.code is TranscriptErrorCode.NO_SUBTITLES
    assert results[2].error is not None
    assert results[2].error.code is TranscriptErrorCode.LANGUAGE_UNAVAILABLE


def test_batch_same_language_type_fallback_obeys_policy() -> None:
    automatic = _track(kind=TrackType.AUTOMATIC)
    source = FakeSource({VIDEO_A: (automatic,)})
    service, _, _ = _service(source)

    fallback = service.generate_batch(
        ((VIDEO_A, "A"),),
        BatchTranscriptPolicy(
            TranscriptFormat.TXT,
            language_code="pt-BR",
            preferred_track_type=TrackType.MANUAL,
            allow_same_language_type_fallback=True,
        ),
    )
    strict = service.generate_batch(
        ((VIDEO_A, "A"),),
        BatchTranscriptPolicy(
            TranscriptFormat.TXT,
            language_code="pt-BR",
            preferred_track_type=TrackType.MANUAL,
            allow_same_language_type_fallback=False,
        ),
    )

    assert fallback[0].state is TranscriptResultState.COMPLETED
    assert fallback[0].track == automatic
    assert strict[0].state is TranscriptResultState.FAILED
    assert strict[0].error is not None
    assert strict[0].error.code is TranscriptErrorCode.TRACK_UNAVAILABLE


def test_batch_generic_portuguese_preference_selects_pt_br_real_track() -> None:
    brazilian = _track(language="pt-BR")
    source = FakeSource({VIDEO_A: (brazilian,)})
    service, _, _ = _service(source)

    results = service.generate_batch(
        ((VIDEO_A, "A"),),
        BatchTranscriptPolicy(TranscriptFormat.TXT, language_code="pt"),
    )

    assert results[0].state is TranscriptResultState.COMPLETED
    assert results[0].track == brazilian
    assert source.obtain_calls == [brazilian]


def test_batch_all_languages_selects_one_track_per_real_language_without_duplicates() -> None:
    pt_manual = _track(language="pt-BR")
    pt_automatic = _track(language="pt-BR", kind=TrackType.AUTOMATIC)
    en_automatic = _track(language="en", kind=TrackType.AUTOMATIC)
    source = FakeSource({VIDEO_A: (pt_manual, pt_manual, pt_automatic, en_automatic)})
    service, _, _ = _service(source)

    results = service.generate_batch(
        ((VIDEO_A, "A"),),
        BatchTranscriptPolicy(
            TranscriptFormat.TXT,
            preferred_track_type=TrackType.MANUAL,
            allow_same_language_type_fallback=True,
            language_mode=BatchLanguageMode.ALL,
        ),
    )

    assert [result.state for result in results] == [
        TranscriptResultState.COMPLETED,
        TranscriptResultState.COMPLETED,
    ]
    assert [(track.language_code, track.track_type) for track in source.obtain_calls] == [
        ("en", TrackType.AUTOMATIC),
        ("pt-BR", TrackType.MANUAL),
    ]


def test_batch_all_languages_strict_source_type_uses_only_existing_matching_tracks() -> None:
    pt_manual = _track(language="pt-BR")
    en_automatic = _track(language="en", kind=TrackType.AUTOMATIC)
    source = FakeSource({VIDEO_A: (pt_manual, en_automatic)})
    service, _, _ = _service(source)

    results = service.generate_batch(
        ((VIDEO_A, "A"),),
        BatchTranscriptPolicy(
            TranscriptFormat.TXT,
            preferred_track_type=TrackType.AUTOMATIC,
            allow_same_language_type_fallback=False,
            language_mode=BatchLanguageMode.ALL,
        ),
    )

    assert len(results) == 1
    assert results[0].track == en_automatic
    assert source.obtain_calls == [en_automatic]


def test_batch_cancellation_stops_before_next_video_and_reports_progress_once() -> None:
    source = FakeSource({VIDEO_A: (_track(VIDEO_A),), VIDEO_B: (_track(VIDEO_B),)})
    service, _, _ = _service(source)
    progress: list[tuple[str, int, int]] = []
    cancelled = False

    def on_result(result: TranscriptResult, index: int, total: int) -> None:
        nonlocal cancelled
        progress.append((result.video_id, index, total))
        cancelled = True

    results = service.generate_batch(
        ((VIDEO_A, "A"), (VIDEO_B, "B")),
        BatchTranscriptPolicy(TranscriptFormat.TXT),
        on_result=on_result,
        is_cancelled=lambda: cancelled,
    )

    assert len(results) == 1
    assert progress == [(VIDEO_A, 1, 2)]
    assert VIDEO_B not in source.discover_calls

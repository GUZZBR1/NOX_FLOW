"""M4 transcript discovery, conversion, duplication and publication use cases."""

from __future__ import annotations

import threading
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from noxflow.application.transcript_conversion import (
    convert_transcript,
    parse_srt,
    parse_vtt,
    validate_transcript_content,
)
from noxflow.domain.errors import PersistenceError
from noxflow.domain.transcript import (
    TRANSCRIPT_SCHEMA_VERSION,
    SubtitleTrack,
    TrackType,
    TranscriptError,
    TranscriptErrorCode,
    TranscriptFormat,
    choose_default_track,
    choose_preferred_track,
    choose_track,
)
from noxflow.ports.transcript import TranscriptSourcePort
from noxflow.ports.transcript_registry import (
    DiscoveredSubtitleTrack,
    TranscriptArtifactKey,
    TranscriptRegistryPort,
)
from noxflow.ports.transcript_storage import (
    ArtifactIntegrityState,
    PublicationState,
    TranscriptStorage,
)


class TranscriptResultState(StrEnum):
    COMPLETED = "completed"
    DUPLICATE = "duplicate"
    CANCELLED = "cancelled"
    NO_SUBTITLES = "no_subtitles"
    FAILED = "failed"


class BatchLanguageMode(StrEnum):
    PREFERRED = "preferred"
    ALL = "all"


@dataclass(frozen=True, slots=True)
class TranscriptDiscovery:
    video_id: str
    title: str
    tracks: tuple[SubtitleTrack, ...]
    default_track: SubtitleTrack | None


@dataclass(frozen=True, slots=True)
class TranscriptResult:
    video_id: str
    title: str
    state: TranscriptResultState
    track: SubtitleTrack | None = None
    format: TranscriptFormat | None = None
    relative_path: Path | None = None
    error: TranscriptError | None = None


@dataclass(frozen=True, slots=True)
class BatchTranscriptPolicy:
    format: TranscriptFormat
    language_code: str | None = None
    preferred_track_type: TrackType = TrackType.MANUAL
    allow_same_language_type_fallback: bool = True
    language_mode: BatchLanguageMode = BatchLanguageMode.PREFERRED

    def __post_init__(self) -> None:
        if not isinstance(self.language_mode, BatchLanguageMode):
            raise ValueError("modo de idioma do lote inválido")
        if self.language_mode is BatchLanguageMode.ALL and self.language_code is not None:
            raise ValueError("todos os idiomas não aceita um idioma específico")


class TranscriptService:
    """Coordinates the M4 pipeline without exposing adapters to the UI."""

    def __init__(
        self,
        source: TranscriptSourcePort,
        storage: TranscriptStorage,
        registry: TranscriptRegistryPort,
    ) -> None:
        self._source = source
        self._storage = storage
        self._registry = registry
        self._cancelled = threading.Event()

    def prepare(self) -> None:
        self._source.prepare()
        self._cancelled.clear()

    def cancel(self) -> None:
        self._cancelled.set()
        self._source.cancel()
        self._storage.cleanup()

    def discover(self, video_id: str, title: str) -> TranscriptDiscovery:
        tracks = self._source.discover(video_id)
        self._persist_discovery(video_id, title, tracks)
        return TranscriptDiscovery(video_id, title, tracks, choose_default_track(tracks))

    def generate(
        self,
        track: SubtitleTrack,
        title: str,
        format: TranscriptFormat,
        *,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> TranscriptResult:
        cancelled = self._cancellation_check(is_cancelled)
        if cancelled():
            return TranscriptResult(track.video_id, title, TranscriptResultState.CANCELLED)

        # Revalidate the exact identity immediately before obtaining the source.
        available = self._source.discover(track.video_id)
        self._persist_discovery(track.video_id, title, available)
        chosen = choose_track(available, stable_key=track.stable_key)
        key = _artifact_key(chosen, format)
        existing = self._registry.find_transcript_artifact(key)

        def validator(content: str) -> bool:
            return validate_transcript_content(content, format)

        if (
            existing is not None
            and existing.status == "completed"
            and existing.relative_path
            and existing.size_bytes is not None
        ):
            inspection = self._storage.inspect(
                Path(existing.relative_path),
                expected_size=existing.size_bytes,
                validator=validator,
            )
            if inspection.state is ArtifactIntegrityState.DUPLICATE:
                return TranscriptResult(
                    track.video_id,
                    title,
                    TranscriptResultState.DUPLICATE,
                    chosen,
                    format,
                    inspection.relative_path,
                )
            if inspection.state is ArtifactIntegrityState.INVALID:
                self._registry.mark_transcript_artifact_invalid(key)
            else:
                self._registry.mark_transcript_artifact_missing(key)

        source = self._source.obtain(chosen, is_cancelled=cancelled)
        if cancelled():
            return TranscriptResult(track.video_id, title, TranscriptResultState.CANCELLED)
        parser = {"vtt": parse_vtt, "srt": parse_srt}.get(source.source_format)
        if parser is None:
            raise TranscriptError(
                TranscriptErrorCode.SOURCE_INVALID,
                "O formato-fonte da transcrição não é suportado.",
            )
        transcript = parser(
            source.content,
            video_id=chosen.video_id,
            title=title,
            language_code=chosen.language_code,
            language_name=chosen.language_name,
            track_type=chosen.track_type,
            url=chosen.source_reference,
        )
        content = convert_transcript(transcript, format)
        if not validate_transcript_content(content, format):
            raise TranscriptError(
                TranscriptErrorCode.VALIDATION_FAILED,
                "A transcrição gerada não passou pela validação.",
            )
        try:
            publication = self._storage.publish(
                key,
                title,
                content,
                validator=validator,
                is_cancelled=cancelled,
            )
        except PersistenceError as error:
            cause: BaseException | None = error
            permission_denied = False
            while cause is not None:
                if isinstance(cause, PermissionError):
                    permission_denied = True
                    break
                cause = cause.__cause__
            raise TranscriptError(
                (
                    TranscriptErrorCode.PERMISSION_DENIED
                    if permission_denied
                    else TranscriptErrorCode.DESTINATION_UNAVAILABLE
                ),
                (
                    "Sem permissão para gravar a transcrição no destino."
                    if permission_denied
                    else "O destino da transcrição não está disponível."
                ),
            ) from error
        if publication.state is PublicationState.CANCELLED:
            return TranscriptResult(track.video_id, title, TranscriptResultState.CANCELLED)
        if publication.relative_path is None or publication.size_bytes is None:
            raise TranscriptError(
                TranscriptErrorCode.DESTINATION_UNAVAILABLE,
                "A transcrição não pôde ser publicada.",
            )
        self._registry.register_transcript_artifact(
            key,
            relative_path=publication.relative_path.as_posix(),
            size_bytes=publication.size_bytes,
        )
        return TranscriptResult(
            track.video_id,
            title,
            TranscriptResultState.COMPLETED,
            chosen,
            format,
            publication.relative_path,
        )

    def generate_batch(
        self,
        videos: Iterable[tuple[str, str]],
        policy: BatchTranscriptPolicy,
        *,
        on_result: Callable[[TranscriptResult, int, int], None] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> tuple[TranscriptResult, ...]:
        planned = tuple(videos)
        results: list[TranscriptResult] = []
        cancelled = self._cancellation_check(is_cancelled)
        for index, (video_id, title) in enumerate(planned, start=1):
            if cancelled():
                break
            try:
                discovery = self.discover(video_id, title)
                selected_tracks = _tracks_for_policy(discovery.tracks, policy)
            except TranscriptError as error:
                state = (
                    TranscriptResultState.NO_SUBTITLES
                    if error.code is TranscriptErrorCode.NO_SUBTITLES
                    else TranscriptResultState.CANCELLED
                    if error.code is TranscriptErrorCode.CANCELLED
                    else TranscriptResultState.FAILED
                )
                selected_tracks = ()
                result = TranscriptResult(video_id, title, state, error=error)
                results.append(result)
                if on_result is not None:
                    on_result(result, index, len(planned))
            for track in selected_tracks:
                try:
                    result = self.generate(track, title, policy.format, is_cancelled=cancelled)
                except TranscriptError as error:
                    state = (
                        TranscriptResultState.CANCELLED
                        if error.code is TranscriptErrorCode.CANCELLED
                        else TranscriptResultState.FAILED
                    )
                    result = TranscriptResult(video_id, title, state, track=track, error=error)
                results.append(result)
                if on_result is not None:
                    on_result(result, index, len(planned))
                if result.state is TranscriptResultState.CANCELLED:
                    break
            if results and results[-1].state is TranscriptResultState.CANCELLED:
                break
        return tuple(results)

    def _persist_discovery(
        self, video_id: str, title: str, tracks: tuple[SubtitleTrack, ...]
    ) -> None:
        self._registry.upsert_video(external_id=video_id, title=title)
        self._registry.upsert_subtitle_tracks(
            video_external_id=video_id,
            tracks=tuple(
                DiscoveredSubtitleTrack(
                    language=track.language_code,
                    track_type=track.track_type.value,
                    display_name=track.language_name,
                    source_format=track.source_format,
                    source_reference=track.source_reference,
                )
                for track in tracks
            ),
        )

    def _cancellation_check(self, external: Callable[[], bool] | None) -> Callable[[], bool]:
        return lambda: self._cancelled.is_set() or bool(external and external())


def _choose_for_policy(
    tracks: tuple[SubtitleTrack, ...], policy: BatchTranscriptPolicy
) -> SubtitleTrack:
    if not tracks:
        raise TranscriptError(
            TranscriptErrorCode.NO_SUBTITLES,
            "Nenhuma transcrição disponível para este vídeo.",
        )
    if policy.language_code is None:
        default = choose_default_track(tracks)
        if default is None:
            raise TranscriptError(
                TranscriptErrorCode.LANGUAGE_UNAVAILABLE,
                "Português não está disponível; escolha outro idioma explicitamente.",
            )
        language = default.language_code
        return choose_preferred_track(
            tracks,
            language_code=language,
            preferred_track_type=policy.preferred_track_type,
            allow_same_language_type_fallback=policy.allow_same_language_type_fallback,
        )
    return choose_preferred_track(
        tracks,
        language_code=policy.language_code,
        preferred_track_type=policy.preferred_track_type,
        allow_same_language_type_fallback=policy.allow_same_language_type_fallback,
    )


def _tracks_for_policy(
    tracks: tuple[SubtitleTrack, ...], policy: BatchTranscriptPolicy
) -> tuple[SubtitleTrack, ...]:
    if policy.language_mode is BatchLanguageMode.PREFERRED:
        return (_choose_for_policy(tracks, policy),)
    if not tracks:
        raise TranscriptError(
            TranscriptErrorCode.NO_SUBTITLES,
            "Nenhuma transcrição disponível para este vídeo.",
        )
    unique = {track.stable_key: track for track in tracks}
    by_language: dict[str, list[SubtitleTrack]] = {}
    for track in unique.values():
        by_language.setdefault(track.stable_key[1], []).append(track)
    selected: list[SubtitleTrack] = []
    for language in sorted(by_language):
        language_tracks = by_language[language]
        preferred = [
            track for track in language_tracks if track.track_type is policy.preferred_track_type
        ]
        if preferred:
            selected.append(min(preferred, key=lambda track: track.source_reference))
        elif policy.allow_same_language_type_fallback:
            selected.append(
                min(
                    language_tracks,
                    key=lambda track: (
                        0 if track.track_type is TrackType.MANUAL else 1,
                        track.source_reference,
                    ),
                )
            )
    if not selected:
        raise TranscriptError(
            TranscriptErrorCode.TRACK_UNAVAILABLE,
            "O tipo de faixa solicitado não está disponível nos idiomas encontrados.",
        )
    return tuple(selected)


def _artifact_key(track: SubtitleTrack, format: TranscriptFormat) -> TranscriptArtifactKey:
    return TranscriptArtifactKey(
        video_external_id=track.video_id,
        artifact_type="transcript",
        language=track.language_code,
        track_type=track.track_type.value,
        transcript_format=format.value,
        schema_version=TRANSCRIPT_SCHEMA_VERSION,
    )

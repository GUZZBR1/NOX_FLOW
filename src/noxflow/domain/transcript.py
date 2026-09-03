"""Pure domain model and selection policy for YouTube transcripts."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite
from typing import Any, Final

from noxflow.domain.errors import NoxFlowError, ValidationError

TRANSCRIPT_SCHEMA_VERSION: Final = "transcript_v1"
_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$", re.ASCII)
_LANGUAGE_CODE = re.compile(r"^[A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)*$", re.ASCII)
_SOURCE_FORMATS: Final = ("vtt", "srt")


class TrackType(StrEnum):
    MANUAL = "manual"
    AUTOMATIC = "automatic"


class TranscriptFormat(StrEnum):
    TXT = "txt"
    MARKDOWN = "markdown"
    SRT = "srt"
    VTT = "vtt"
    JSON = "json"


class TranscriptAvailability(StrEnum):
    UNKNOWN = "unknown"
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"


class TranscriptErrorCode(StrEnum):
    TOOL_MISSING = "tool_missing"
    TOOL_INCOMPATIBLE = "tool_incompatible"
    NO_SUBTITLES = "no_subtitles"
    LANGUAGE_UNAVAILABLE = "language_unavailable"
    TRACK_UNAVAILABLE = "track_unavailable"
    SOURCE_DOWNLOAD_FAILED = "source_download_failed"
    SOURCE_TOO_LARGE = "source_too_large"
    SOURCE_INVALID = "source_invalid"
    TRANSCRIPT_EMPTY = "transcript_empty"
    PARSE_FAILED = "parse_failed"
    CONVERSION_FAILED = "conversion_failed"
    VALIDATION_FAILED = "validation_failed"
    DESTINATION_UNAVAILABLE = "destination_unavailable"
    PERMISSION_DENIED = "permission_denied"
    CANCELLED = "cancelled"
    TIMEOUT = "timeout"
    NETWORK_ERROR = "network_error"
    INTERNAL = "internal"


class TranscriptError(NoxFlowError):
    def __init__(
        self,
        code: TranscriptErrorCode,
        user_message: str,
        *,
        technical_detail: str | None = None,
    ) -> None:
        super().__init__(user_message)
        self.code = code
        self.user_message = user_message
        self.technical_detail = technical_detail


@dataclass(frozen=True, slots=True)
class SubtitleTrack:
    video_id: str
    language_code: str
    language_name: str
    track_type: TrackType
    source_format: str
    source_reference: str

    def __post_init__(self) -> None:
        if not isinstance(self.video_id, str) or not _VIDEO_ID.fullmatch(self.video_id):
            raise ValidationError("video_id da faixa inválido")
        if (
            not _valid_language_code(self.language_code)
            or _language_key(self.language_code) == "live-chat"
        ):
            raise ValidationError("código de idioma da faixa inválido")
        if not isinstance(self.language_name, str) or not self.language_name.strip():
            raise ValidationError("nome de idioma da faixa vazio")
        if not isinstance(self.track_type, TrackType):
            raise ValidationError("tipo de faixa inválido")
        if not isinstance(self.source_format, str) or not self.source_format.strip():
            raise ValidationError("formato-fonte da faixa vazio")
        if not isinstance(self.source_reference, str) or not self.source_reference.strip():
            raise ValidationError("referência-fonte da faixa vazia")

    @property
    def stable_key(self) -> tuple[str, str, TrackType]:
        """Logical identity; deliberately independent from list order and remote URL."""
        return (self.video_id, _language_key(self.language_code), self.track_type)


@dataclass(frozen=True, slots=True)
class TranscriptSegment:
    sequence: int
    start: float
    end: float
    text: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.sequence, int)
            or isinstance(self.sequence, bool)
            or self.sequence < 1
        ):
            raise ValidationError("sequência de segmento inválida")
        if (
            not isinstance(self.start, (int, float))
            or isinstance(self.start, bool)
            or not isinstance(self.end, (int, float))
            or isinstance(self.end, bool)
        ):
            raise ValidationError("timestamp de segmento inválido")
        if not isfinite(self.start) or not isfinite(self.end):
            raise ValidationError("timestamp de segmento não finito")
        if self.start < 0 or self.end < self.start:
            raise ValidationError("intervalo de segmento inválido")
        normalized = _normalize_text(self.text)
        if not normalized:
            raise ValidationError("texto de segmento vazio")
        object.__setattr__(self, "text", normalized)


@dataclass(frozen=True, slots=True)
class Transcript:
    video_id: str
    title: str
    url: str | None
    channel: str | None
    language_code: str
    language_name: str
    track_type: TrackType
    segments: tuple[TranscriptSegment, ...]
    source_format: str = "vtt"

    def __post_init__(self) -> None:
        if not isinstance(self.video_id, str) or not _VIDEO_ID.fullmatch(self.video_id):
            raise ValidationError("video_id da transcrição inválido")
        if not isinstance(self.title, str) or not self.title.strip():
            raise ValidationError("título da transcrição vazio")
        if not _valid_language_code(self.language_code):
            raise ValidationError("código de idioma da transcrição inválido")
        if not isinstance(self.language_name, str) or not self.language_name.strip():
            raise ValidationError("nome de idioma da transcrição vazio")
        if not isinstance(self.track_type, TrackType):
            raise ValidationError("tipo de faixa da transcrição inválido")
        if self.url is not None and (
            not isinstance(self.url, str) or not self.url.startswith(("http://", "https://"))
        ):
            raise ValidationError("URL da transcrição inválida")
        if self.channel is not None and not isinstance(self.channel, str):
            raise ValidationError("canal da transcrição inválido")
        if not isinstance(self.source_format, str) or not self.source_format.strip():
            raise ValidationError("formato-fonte da transcrição vazio")
        segments = tuple(self.segments)
        if not segments:
            raise TranscriptError(
                TranscriptErrorCode.TRANSCRIPT_EMPTY,
                "A transcrição não possui conteúdo textual útil.",
            )
        previous_timing: tuple[float, float] | None = None
        for expected_sequence, segment in enumerate(segments, start=1):
            if not isinstance(segment, TranscriptSegment):
                raise ValidationError("segmento da transcrição inválido")
            if segment.sequence != expected_sequence:
                raise ValidationError("sequência de segmentos não é contínua")
            timing = (segment.start, segment.end)
            if previous_timing is not None and timing < previous_timing:
                raise ValidationError("segmentos estão fora de ordem temporal")
            previous_timing = timing
        object.__setattr__(self, "segments", segments)


def discover_subtitle_tracks(
    video_id: str,
    payload: Mapping[str, object],
) -> tuple[SubtitleTrack, ...]:
    """Normalize the small useful subset of a yt-dlp subtitle response."""
    if not isinstance(video_id, str) or not _VIDEO_ID.fullmatch(video_id):
        raise ValidationError("video_id inválido para descoberta")
    tracks: list[SubtitleTrack] = []
    tracks.extend(_discover_kind(video_id, payload.get("subtitles"), TrackType.MANUAL))
    tracks.extend(_discover_kind(video_id, payload.get("automatic_captions"), TrackType.AUTOMATIC))
    unique = {track.stable_key: track for track in tracks}
    return tuple(sorted(unique.values(), key=_track_sort_key))


def choose_default_track(tracks: Iterable[SubtitleTrack]) -> SubtitleTrack | None:
    """Choose Portuguese deterministically, preferring manual within a variant."""
    portuguese = [track for track in tracks if _portuguese_rank(track.language_code) is not None]
    if not portuguese:
        return None
    return min(portuguese, key=_default_track_sort_key)


def choose_preferred_track(
    tracks: Iterable[SubtitleTrack],
    *,
    language_code: str,
    preferred_track_type: TrackType,
    allow_same_language_type_fallback: bool,
) -> SubtitleTrack:
    """Resolve a language preference without weakening exact track selection.

    A generic Portuguese preference may select an available Portuguese variant.
    A regional Portuguese preference may fall back to generic ``pt``. The
    returned track always retains the actual language tag discovered remotely.
    """
    available = tuple(tracks)
    if not available:
        raise TranscriptError(
            TranscriptErrorCode.NO_SUBTITLES,
            "Nenhuma transcrição disponível para este vídeo.",
        )
    ranked = [
        (rank, track)
        for track in available
        if (rank := _language_preference_rank(language_code, track.language_code)) is not None
    ]
    if not ranked:
        names = ", ".join(dict.fromkeys(track.language_name for track in available))
        raise TranscriptError(
            TranscriptErrorCode.LANGUAGE_UNAVAILABLE,
            f"O idioma solicitado não está disponível. Idiomas disponíveis: {names}.",
        )
    selected_language = min(
        ranked,
        key=lambda item: (
            item[0],
            _language_key(item[1].language_code),
            0 if item[1].track_type is TrackType.MANUAL else 1,
            item[1].source_reference,
        ),
    )[1].language_code
    try:
        return choose_track(
            available,
            language_code=selected_language,
            track_type=preferred_track_type,
        )
    except TranscriptError as error:
        if (
            error.code is not TranscriptErrorCode.TRACK_UNAVAILABLE
            or not allow_same_language_type_fallback
        ):
            raise
    return choose_track(available, language_code=selected_language)


def choose_track(
    tracks: Iterable[SubtitleTrack],
    *,
    stable_key: tuple[str, str, TrackType] | None = None,
    language_code: str | None = None,
    track_type: TrackType | None = None,
) -> SubtitleTrack:
    """Resolve an explicit choice, without silently changing language or track type."""
    available = tuple(tracks)
    if not available:
        raise TranscriptError(
            TranscriptErrorCode.NO_SUBTITLES,
            "Nenhuma transcrição disponível para este vídeo.",
        )
    if stable_key is not None:
        for track in available:
            if track.stable_key == stable_key:
                return track
        raise TranscriptError(
            TranscriptErrorCode.TRACK_UNAVAILABLE,
            "A faixa de transcrição escolhida não está mais disponível.",
        )
    if language_code is None:
        raise TranscriptError(
            TranscriptErrorCode.LANGUAGE_UNAVAILABLE,
            "Escolha um dos idiomas de transcrição disponíveis.",
        )
    requested_language = _language_key(language_code)
    language_matches = [
        track for track in available if _language_key(track.language_code) == requested_language
    ]
    if not language_matches:
        names = ", ".join(dict.fromkeys(track.language_name for track in available))
        raise TranscriptError(
            TranscriptErrorCode.LANGUAGE_UNAVAILABLE,
            f"O idioma solicitado não está disponível. Idiomas disponíveis: {names}.",
        )
    if track_type is not None:
        for track in language_matches:
            if track.track_type is track_type:
                return track
        raise TranscriptError(
            TranscriptErrorCode.TRACK_UNAVAILABLE,
            "O tipo de faixa solicitado não está disponível nesse idioma.",
        )
    return min(language_matches, key=lambda track: track.track_type is TrackType.AUTOMATIC)


def _discover_kind(
    video_id: str,
    raw: object,
    track_type: TrackType,
) -> list[SubtitleTrack]:
    if not isinstance(raw, Mapping):
        return []
    result: list[SubtitleTrack] = []
    for raw_language, raw_variants in raw.items():
        language_code = str(raw_language)
        if _language_key(language_code) == "live-chat" or not _valid_language_code(language_code):
            continue
        if not isinstance(raw_variants, Sequence) or isinstance(raw_variants, (str, bytes)):
            continue
        variants = [variant for variant in raw_variants if isinstance(variant, Mapping)]
        usable = [item for variant in variants if (item := _variant_data(variant)) is not None]
        if not usable:
            continue
        source_format, source_reference, language_name = min(
            usable,
            key=lambda item: (
                _SOURCE_FORMATS.index(item[0]) if item[0] in _SOURCE_FORMATS else 99,
                item[0],
                item[1],
            ),
        )
        result.append(
            SubtitleTrack(
                video_id=video_id,
                language_code=language_code,
                language_name=language_name or language_code,
                track_type=track_type,
                source_format=source_format,
                source_reference=source_reference,
            )
        )
    return result


def _variant_data(variant: Mapping[Any, Any]) -> tuple[str, str, str | None] | None:
    source_format = variant.get("ext")
    source_reference = variant.get("url")
    if not isinstance(source_format, str) or not source_format.strip():
        return None
    if not isinstance(source_reference, str) or not source_reference.strip():
        return None
    raw_name = variant.get("name")
    language_name = raw_name.strip() if isinstance(raw_name, str) and raw_name.strip() else None
    return (source_format.strip().lower(), source_reference, language_name)


def _valid_language_code(value: object) -> bool:
    return isinstance(value, str) and _LANGUAGE_CODE.fullmatch(value) is not None


def _language_key(value: str) -> str:
    return value.replace("_", "-").casefold()


def _portuguese_rank(value: str) -> int | None:
    key = _language_key(value)
    if key == "pt-br":
        return 0
    if key == "pt":
        return 1
    if key.startswith("pt-"):
        return 2
    return None


def _language_preference_rank(preference: str, candidate: str) -> int | None:
    requested = _language_key(preference)
    available = _language_key(candidate)
    if requested == "pt":
        if available == "pt-br":
            return 0
        if available == "pt":
            return 1
        if available.startswith("pt-"):
            return 2
        return None
    if available == requested:
        return 0
    if requested.startswith("pt-") and available == "pt":
        return 1
    return None


def _track_sort_key(track: SubtitleTrack) -> tuple[str, int, str, str]:
    return (
        _language_key(track.language_code),
        0 if track.track_type is TrackType.MANUAL else 1,
        track.source_format,
        track.source_reference,
    )


def _default_track_sort_key(track: SubtitleTrack) -> tuple[int, int, str]:
    rank = _portuguese_rank(track.language_code)
    assert rank is not None
    return (rank, 0 if track.track_type is TrackType.MANUAL else 1, track.source_reference)


def _normalize_text(value: str) -> str:
    if not isinstance(value, str):
        raise ValidationError("texto de segmento inválido")
    normalized = value.replace("\r\n", "\n").replace("\r", "\n")
    # Empty lines inside a cue are separator syntax in SRT/WebVTT, not payload.
    # Dropping whitespace-only lines keeps the textual content while ensuring the
    # normalized model can be rendered safely by every supported converter.
    lines = [line for raw_line in normalized.split("\n") if (line := " ".join(raw_line.split()))]
    return "\n".join(lines)

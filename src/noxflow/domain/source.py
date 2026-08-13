"""Multi-item sources (playlists and channels) domain types.

This module is framework-independent. It defines the in-memory representation
of an analyzed source, its items, the analysis states and the typed errors
that travel across layers.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from math import isfinite
from re import fullmatch
from typing import Final

from noxflow.domain.errors import NoxFlowError, ValidationError
from noxflow.domain.video import Availability

_VIDEO_ID_PATTERN: Final[str] = r"[A-Za-z0-9_-]{11}"
_PLAYLIST_ID_PATTERN: Final[str] = r"[A-Za-z0-9_-]{2,64}"
_CHANNEL_ID_PATTERN: Final[str] = r"UC[A-Za-z0-9_-]{20,32}"
_HANDLE_PATTERN: Final[str] = r"[A-Za-z0-9._-]{3,40}"
_CUSTOM_NAME_PATTERN: Final[str] = r"[A-Za-z0-9._-]{2,40}"
_MAX_TITLE_LENGTH: Final[int] = 500
_MAX_CHANNEL_LENGTH: Final[int] = 200


class SourceKind(StrEnum):
    VIDEO = "video"
    PLAYLIST = "playlist"
    CHANNEL = "channel"


class SourceAnalysisState(StrEnum):
    IDLE = "idle"
    VALIDATING = "validating"
    ANALYZING = "analyzing"
    PARTIAL = "partial"
    COMPLETED = "completed"
    CANCELLING = "cancelling"
    CANCELLED_PARTIAL = "cancelled_partial"
    RECOVERABLE_ERROR = "recoverable_error"
    FATAL_ERROR = "fatal_error"


class SourceAnalysisErrorCode(StrEnum):
    TOOL_MISSING = "tool_missing"
    TOOL_INCOMPATIBLE = "tool_incompatible"
    NETWORK = "network"
    TIMEOUT = "timeout"
    NOT_FOUND = "not_found"
    PRIVATE = "private"
    REGION_BLOCKED = "region_blocked"
    RESTRICTED = "restricted"
    UNAVAILABLE = "unavailable"
    INVALID_RESPONSE = "invalid_response"
    OUTPUT_LIMIT = "output_limit"
    PROCESS_FAILED = "process_failed"
    CANCELLED = "cancelled"
    NO_RESULTS = "no_results"
    INTERNAL = "internal"


class LocalItemState(StrEnum):
    """Local technical state known to the application.

    This intentionally does NOT represent M4+ progress; only the small
    set of states the application actually tracks today.
    """

    UNKNOWN = "unknown"
    ANALYZED = "analyzed"
    UNREACHABLE = "unreachable"


class SourceAnalysisError(NoxFlowError):
    def __init__(
        self,
        code: SourceAnalysisErrorCode,
        user_message: str,
        *,
        technical_detail: str | None = None,
    ) -> None:
        super().__init__(user_message)
        self.code = code
        self.user_message = user_message
        self.technical_detail = technical_detail


@dataclass(frozen=True, slots=True, repr=False)
class SourceRef:
    kind: SourceKind
    external_id: str
    canonical_url: str
    title: str | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        if not isinstance(self.kind, SourceKind):
            raise ValidationError("Tipo de origem inválido.")
        if not isinstance(self.external_id, str) or not self.external_id.strip():
            raise ValidationError("Identificador externo vazio.")
        if len(self.external_id) > 255:
            raise ValidationError("Identificador externo excede 255 caracteres.")
        if not isinstance(self.canonical_url, str) or not self.canonical_url.strip():
            raise ValidationError("URL canônica vazia.")
        if len(self.canonical_url) > 2_048:
            raise ValidationError("URL canônica excede 2048 caracteres.")
        if not self.canonical_url.lower().startswith(("http://", "https://")):
            raise ValidationError("URL canônica deve usar http(s).")

    def __repr__(self) -> str:  # pragma: no cover - trivial redacted repr
        return f"SourceRef(<redacted>, kind={self.kind.value})"


@dataclass(frozen=True, slots=True)
class SourceItem:
    video_id: str
    title: str
    position: int | None = None
    upload_date: date | None = None
    duration_seconds: float | None = None
    availability: Availability = Availability.UNKNOWN
    channel_external_id: str | None = None
    url: str | None = None
    local_state: LocalItemState = LocalItemState.ANALYZED

    def __post_init__(self) -> None:
        if not isinstance(self.video_id, str) or not _matches(self.video_id, _VIDEO_ID_PATTERN):
            raise ValidationError("video_id inválido")
        if not isinstance(self.title, str) or not self.title.strip():
            raise ValidationError("título inválido")
        if len(self.title) > _MAX_TITLE_LENGTH:
            raise ValidationError("título excede o limite")
        if self.position is not None and self.position < 0:
            raise ValidationError("posição inválida")
        if self.duration_seconds is not None and (
            not isfinite(self.duration_seconds) or self.duration_seconds < 0
        ):
            raise ValidationError("duração inválida")
        if (
            self.channel_external_id is not None
            and len(self.channel_external_id) > _MAX_CHANNEL_LENGTH
        ):
            raise ValidationError("ID de canal excede o limite")
        if not isinstance(self.availability, Availability):
            raise ValidationError("availability inválida")
        if not isinstance(self.local_state, LocalItemState):
            raise ValidationError("estado local inválido")

    @property
    def duration_formatted(self) -> str | None:
        if self.duration_seconds is None or self.duration_seconds < 0:
            return None
        total = int(self.duration_seconds)
        h, rem = divmod(total, 3600)
        m, s = divmod(rem, 60)
        return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _matches(value: str, pattern: str) -> bool:
    return fullmatch(pattern, value) is not None

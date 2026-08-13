from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import cast

type JsonScalar = str | int | float | bool | None
type JsonValue = JsonScalar | list[JsonValue] | dict[str, JsonValue]


class SourceKind(StrEnum):
    VIDEO = "video"
    PLAYLIST = "playlist"
    CHANNEL = "channel"
    AMBIGUOUS = "ambiguous"
    UNSUPPORTED = "unsupported"
    INVALID = "invalid"


class SubtitleKind(StrEnum):
    MANUAL = "manual"
    AUTOMATIC = "automatic"


@dataclass(frozen=True, slots=True)
class Classification:
    kind: SourceKind
    normalized_url: str | None
    reason: str
    needs_confirmation: bool = False


@dataclass(frozen=True, slots=True)
class SubtitleTrack:
    language: str
    kind: SubtitleKind
    formats: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ValidationResult:
    valid: bool
    media_type: str
    path: str
    checks: dict[str, bool]
    details: dict[str, JsonValue] = field(default_factory=dict)
    errors: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, JsonValue]:
        return cast(dict[str, JsonValue], asdict(self))


@dataclass(frozen=True, slots=True)
class ProbeError:
    code: str
    message: str
    technical_detail: str | None = None

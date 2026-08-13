from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date
from enum import StrEnum
from math import isfinite
from urllib.parse import parse_qs, urlsplit

from noxflow.domain.errors import NoxFlowError, ValidationError

_ID = re.compile(r"^[A-Za-z0-9_-]{11}$", re.ASCII)
_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
_MAX_URL_LENGTH = 2_048


class VideoUrlErrorCode(StrEnum):
    EMPTY = "empty"
    INVALID = "invalid"
    UNSUPPORTED = "unsupported"
    LATER_STAGE = "later_stage"


class VideoAnalysisErrorCode(StrEnum):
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
    INTERNAL = "internal"


class VideoUrlError(ValidationError):
    def __init__(self, code: VideoUrlErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


class VideoAnalysisError(NoxFlowError):
    def __init__(
        self,
        code: VideoAnalysisErrorCode,
        user_message: str,
        *,
        technical_detail: str | None = None,
    ) -> None:
        super().__init__(user_message)
        self.code = code
        self.user_message = user_message
        self.technical_detail = technical_detail


class Availability(StrEnum):
    UNKNOWN = "unknown"
    PUBLIC = "public"
    PRIVATE = "private"
    UNAVAILABLE = "unavailable"
    UNLISTED = "unlisted"
    PREMIUM_ONLY = "premium_only"
    SUBSCRIBER_ONLY = "subscriber_only"
    NEEDS_AUTH = "needs_auth"


class LiveStatus(StrEnum):
    NONE = "none"
    IS_LIVE = "is_live"
    UPCOMING = "upcoming"
    COMPLETED = "completed"


class VideoAnalysisState(StrEnum):
    IDLE = "idle"
    VALIDATING = "validating"
    ANALYZING = "analyzing"
    COMPLETED = "completed"
    WARNING = "warning"
    FAILED = "failed"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True, repr=False)
class VideoUrl:
    video_id: str
    provided: str | None = field(default=None, compare=False, repr=False)

    def __post_init__(self) -> None:
        if not _ID.fullmatch(self.video_id):
            raise VideoUrlError(VideoUrlErrorCode.INVALID, "ID de vídeo inválido")

    @property
    def normalized(self) -> str:
        return f"https://www.youtube.com/watch?v={self.video_id}"

    def __repr__(self) -> str:
        return "VideoUrl(<redacted>)"

    @classmethod
    def parse(cls, raw: str) -> VideoUrl:
        value = raw.strip()
        if not value or any(ch.isspace() for ch in value):
            code = VideoUrlErrorCode.EMPTY if not value else VideoUrlErrorCode.INVALID
            raise VideoUrlError(code, "URL vazia ou múltipla")
        if len(value) > _MAX_URL_LENGTH:
            raise VideoUrlError(VideoUrlErrorCode.INVALID, "URL excessivamente longa")
        candidate = value if "://" in value else f"https://{value}"
        try:
            parts = urlsplit(candidate)
            host = (parts.hostname or "").lower()
            port = parts.port
        except ValueError as exc:
            raise VideoUrlError(VideoUrlErrorCode.INVALID, "URL inválida") from exc
        if parts.username is not None or parts.password is not None or port not in (None, 80, 443):
            raise VideoUrlError(
                VideoUrlErrorCode.INVALID, "URL contém credenciais ou porta inválida"
            )
        if parts.scheme not in {"http", "https"} or host not in _HOSTS:
            raise VideoUrlError(VideoUrlErrorCode.UNSUPPORTED, "domínio ou esquema não suportado")
        query = parse_qs(parts.query)
        path = parts.path.rstrip("/")
        if host == "youtu.be":
            segments = path.lstrip("/").split("/")
            ident = segments[0] if len(segments) == 1 else ""
        elif path == "/watch":
            values = query.get("v", [])
            if not values and "list" in query:
                raise VideoUrlError(
                    VideoUrlErrorCode.LATER_STAGE, "playlists serão tratadas em etapa posterior"
                )
            ident = values[0] if len(values) == 1 else ""
        elif len(segments := path.split("/")) == 3 and segments[1] in {
            "shorts",
            "live",
            "embed",
        }:
            ident = segments[2]
        else:
            raise VideoUrlError(
                VideoUrlErrorCode.LATER_STAGE,
                "este tipo de URL será tratado em etapa posterior",
            )
        if not _ID.fullmatch(ident):
            raise VideoUrlError(VideoUrlErrorCode.INVALID, "ID de vídeo inválido")
        return cls(ident, provided=value)


@dataclass(frozen=True, slots=True)
class VideoMetadata:
    video_id: str
    title: str
    channel: str | None = None
    channel_id: str | None = None
    duration_seconds: float | None = None
    upload_date: date | None = None
    description: str | None = None
    view_count: int | None = None
    availability: Availability = Availability.UNKNOWN
    live_status: LiveStatus = LiveStatus.NONE
    webpage_url: str | None = None
    thumbnail_url: str | None = None
    warning: str | None = None

    def __post_init__(self) -> None:
        if not _ID.fullmatch(self.video_id) or not self.title.strip():
            raise ValidationError("metadados obrigatórios inválidos")
        if self.duration_seconds is not None and (
            not isfinite(self.duration_seconds) or self.duration_seconds < 0
        ):
            raise ValidationError("duração inválida")

    @property
    def duration_formatted(self) -> str | None:
        if self.duration_seconds is None or self.duration_seconds < 0:
            return None
        total = int(self.duration_seconds)
        h, rem = divmod(total, 3600)
        m, s = divmod(rem, 60)
        return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"

    @property
    def description_summary(self) -> str | None:
        if self.description is None:
            return None
        normalized = " ".join(self.description.split())
        return normalized if len(normalized) <= 280 else f"{normalized[:277].rstrip()}..."

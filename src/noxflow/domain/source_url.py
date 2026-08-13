"""URL parsing and classification for multi-item sources.

Extends the M2 URL allow-list with playlist and channel forms without
relaxing the security guarantees established in M2. The same allow-list
of YouTube hosts and the same credential/port/Unicode protections apply.
"""

from __future__ import annotations

from re import ASCII, fullmatch
from urllib.parse import parse_qs, urlsplit

from noxflow.domain.errors import ValidationError
from noxflow.domain.source import SourceKind, SourceRef
from noxflow.domain.video import VideoUrl, VideoUrlError, VideoUrlErrorCode

__all__ = [
    "SourceUrlError",
    "VideoUrl",
    "VideoUrlErrorCode",
    "classify",
    "parse",
]

_HOSTS: frozenset[str] = frozenset(
    {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}
)
_MAX_URL_LENGTH = 2_048
_VIDEO_ID = r"[A-Za-z0-9_-]{11}"
_PLAYLIST_ID = r"[A-Za-z0-9_-]{2,64}"
_CHANNEL_ID = r"UC[A-Za-z0-9_-]{20,32}"
_HANDLE = r"[A-Za-z0-9._-]{3,40}"
_CUSTOM_NAME = r"[A-Za-z0-9._-]{2,40}"


class SourceUrlError(ValidationError):
    """Raised when the URL cannot be classified or normalized for sources."""

    def __init__(self, code: VideoUrlErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code


def classify(raw: str) -> SourceKind | None:
    """Return the kind of source the URL points to, or None if unsupported.

    Performs the same host/credential/port validation as M2. Invalid
    input returns ``None``; this function never raises for malformed
    inputs (use :func:`parse` for strict parsing).
    """
    try:
        parts = _safe_split(raw)
    except (SourceUrlError, VideoUrlError):
        return None
    if parts is None:
        return None
    host, path, query = parts
    path = path.rstrip("/")
    if host == "youtu.be":
        segments = path.lstrip("/").split("/")
        # youtu.be/<id> is a video. youtu.be/<id>/<anything> is unsupported.
        if len(segments) == 1 and _valid(_VIDEO_ID, segments[0]):
            return SourceKind.VIDEO
        return None
    if path == "/playlist":
        if _valid(_PLAYLIST_ID, query.get("list", [""])[0]):
            return SourceKind.PLAYLIST
        return None
    if path == "/watch":
        video_id = query.get("v", [""])[0]
        if _valid(_VIDEO_ID, video_id):
            return SourceKind.VIDEO
        return None
    if path.startswith("/channel/"):
        ident = path.removeprefix("/channel/")
        if _valid(_CHANNEL_ID, ident):
            return SourceKind.CHANNEL
        return None
    if path.startswith("/@"):
        ident = path.removeprefix("/@")
        if _valid(_HANDLE, ident):
            return SourceKind.CHANNEL
        return None
    if path.startswith("/c/"):
        ident = path.removeprefix("/c/").split("/")[0]
        if _valid(_CUSTOM_NAME, ident):
            return SourceKind.CHANNEL
        return None
    if path.startswith("/user/"):
        ident = path.removeprefix("/user/").split("/")[0]
        if _valid(_CUSTOM_NAME, ident):
            return SourceKind.CHANNEL
        return None
    if path.startswith("/shorts/") or path.startswith("/live/") or path.startswith("/embed/"):
        ident = path.split("/", 2)[2]
        if _valid(_VIDEO_ID, ident):
            return SourceKind.VIDEO
        return None
    return None


def parse(raw: str) -> SourceRef:
    """Parse a URL into a SourceRef, accepting VIDEO/PLAYLIST/CHANNEL."""
    parts = _safe_split(raw)
    if parts is None:
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "URL inválida")
    host, path, query = parts
    path = path.rstrip("/")

    if host == "youtu.be":
        segments = path.lstrip("/").split("/")
        if len(segments) == 1 and _valid(_VIDEO_ID, segments[0]):
            return SourceRef(
                kind=SourceKind.VIDEO,
                external_id=segments[0],
                canonical_url=f"https://www.youtube.com/watch?v={segments[0]}",
            )
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "URL inválida")

    if path == "/playlist":
        ident = query.get("list", [""])[0]
        if _valid(_PLAYLIST_ID, ident):
            return SourceRef(
                kind=SourceKind.PLAYLIST,
                external_id=ident,
                canonical_url=f"https://www.youtube.com/playlist?list={ident}",
            )
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "ID de playlist inválido")

    if path == "/watch":
        ident = query.get("v", [""])[0]
        if _valid(_VIDEO_ID, ident):
            return SourceRef(
                kind=SourceKind.VIDEO,
                external_id=ident,
                canonical_url=f"https://www.youtube.com/watch?v={ident}",
            )
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "ID de vídeo inválido")

    if path.startswith("/channel/"):
        ident = path.removeprefix("/channel/")
        if _valid(_CHANNEL_ID, ident):
            return SourceRef(
                kind=SourceKind.CHANNEL,
                external_id=ident,
                canonical_url=f"https://www.youtube.com/channel/{ident}",
            )
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "ID de canal inválido")

    if path.startswith("/@"):
        ident = path.removeprefix("/@")
        if _valid(_HANDLE, ident):
            return SourceRef(
                kind=SourceKind.CHANNEL,
                external_id=f"@{ident}",
                canonical_url=f"https://www.youtube.com/@{ident}",
            )
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "Handle inválido")

    if path.startswith("/c/"):
        ident = path.removeprefix("/c/").split("/")[0]
        if _valid(_CUSTOM_NAME, ident):
            return SourceRef(
                kind=SourceKind.CHANNEL,
                external_id=f"c/{ident}",
                canonical_url=f"https://www.youtube.com/c/{ident}",
            )
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "Nome personalizado inválido")

    if path.startswith("/user/"):
        ident = path.removeprefix("/user/").split("/")[0]
        if _valid(_CUSTOM_NAME, ident):
            return SourceRef(
                kind=SourceKind.CHANNEL,
                external_id=f"user/{ident}",
                canonical_url=f"https://www.youtube.com/user/{ident}",
            )
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "Nome de usuário inválido")

    if path.startswith("/shorts/") or path.startswith("/live/") or path.startswith("/embed/"):
        ident = path.split("/", 2)[2]
        if _valid(_VIDEO_ID, ident):
            return SourceRef(
                kind=SourceKind.VIDEO,
                external_id=ident,
                canonical_url=f"https://www.youtube.com/watch?v={ident}",
            )
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "ID de vídeo inválido")

    raise SourceUrlError(VideoUrlErrorCode.UNSUPPORTED, "URL não suportada para esta etapa")


def _valid(pattern: str, value: str) -> bool:
    return bool(value) and fullmatch(pattern, value, flags=ASCII) is not None


def _safe_split(raw: str) -> tuple[str, str, dict[str, list[str]]] | None:
    """Apply the M2 allow-list and return (host, path, query-dict).

    Returns None if the input is empty or has the wrong shape. Raises
    SourceUrlError when the input is malformed (whitespace, multiple
    URLs, credentials, unsupported host, long URL, etc.).
    """
    value = raw.strip()
    if not value:
        return None
    if any(ch.isspace() for ch in value):
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "URL vazia ou múltipla")
    if len(value) > _MAX_URL_LENGTH:
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "URL excessivamente longa")
    candidate = value if "://" in value else f"https://{value}"
    try:
        parts = urlsplit(candidate)
    except ValueError as exc:
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "URL inválida") from exc
    if (
        parts.username is not None
        or parts.password is not None
        or parts.port not in (None, 80, 443)
    ):
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "URL contém credenciais ou porta inválida")
    if parts.scheme not in {"http", "https"}:
        raise SourceUrlError(VideoUrlErrorCode.UNSUPPORTED, "esquema não suportado")
    host = (parts.hostname or "").lower()
    if host not in _HOSTS:
        raise SourceUrlError(VideoUrlErrorCode.UNSUPPORTED, "domínio ou esquema não suportado")
    return host, parts.path, parse_qs(parts.query, keep_blank_values=False)


# Re-export VideoUrl.parse so M3 callers can use one path for "anything".
__all__ = [
    "SourceKind",
    "SourceRef",
    "SourceUrlError",
    "VideoUrl",
    "classify",
    "parse",
]

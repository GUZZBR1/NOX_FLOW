"""Canonical URL parsing and classification for YouTube sources."""

from __future__ import annotations

from dataclasses import dataclass
from re import ASCII, fullmatch
from urllib.parse import parse_qs, urlsplit

from noxflow.domain.errors import ValidationError
from noxflow.domain.source import SourceKind, SourceRef
from noxflow.domain.video import VideoUrl, VideoUrlError, VideoUrlErrorCode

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


@dataclass(frozen=True, slots=True)
class SourceUrlResolution:
    """Canonical URL decision, including optional playlist context for a video."""

    source: SourceRef
    playlist_context: SourceRef | None = None

    @property
    def kind(self) -> SourceKind:
        return self.source.kind


def classify(raw: str) -> SourceKind | None:
    """Return the canonical source kind, or ``None`` for an invalid URL."""
    try:
        return resolve(raw).kind
    except (SourceUrlError, VideoUrlError):
        return None


def parse(raw: str) -> SourceRef:
    """Parse a URL into its primary VIDEO, PLAYLIST, or CHANNEL reference."""
    return resolve(raw).source


def resolve(raw: str) -> SourceUrlResolution:
    """Resolve a supported URL using the single deterministic routing policy.

    A valid video identifier always wins over a playlist query parameter. The
    playlist is retained separately so callers may offer a secondary playlist
    action without changing the primary video route.
    """
    parts = _safe_split(raw)
    if parts is None:
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "URL inválida")
    host, path, query = parts
    path = path.rstrip("/")

    if host == "youtu.be":
        segments = path.lstrip("/").split("/")
        if len(segments) == 1 and _valid(_VIDEO_ID, segments[0]):
            return _video_resolution(segments[0], _query_identifier(query, "list", _PLAYLIST_ID))
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "URL inválida")

    if path == "/playlist":
        playlist_id = _query_identifier(query, "list", _PLAYLIST_ID)
        if playlist_id is not None:
            return SourceUrlResolution(_playlist_ref(playlist_id))
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "ID de playlist inválido")

    if path == "/watch":
        video_id = _query_identifier(query, "v", _VIDEO_ID)
        playlist_id = _query_identifier(query, "list", _PLAYLIST_ID)
        if video_id is not None:
            return _video_resolution(video_id, playlist_id)
        if playlist_id is not None and "v" not in query:
            return SourceUrlResolution(_playlist_ref(playlist_id))
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "ID de vídeo inválido")

    if path.startswith("/channel/"):
        ident = path.removeprefix("/channel/").split("/")[0]
        if _valid(_CHANNEL_ID, ident):
            return SourceUrlResolution(
                SourceRef(
                    kind=SourceKind.CHANNEL,
                    external_id=ident,
                    canonical_url=f"https://www.youtube.com/channel/{ident}",
                )
            )
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "ID de canal inválido")

    if path.startswith("/@"):
        ident = path.removeprefix("/@").split("/")[0]
        if _valid(_HANDLE, ident):
            return SourceUrlResolution(
                SourceRef(
                    kind=SourceKind.CHANNEL,
                    external_id=f"@{ident}",
                    canonical_url=f"https://www.youtube.com/@{ident}",
                )
            )
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "Handle inválido")

    if path.startswith("/c/"):
        ident = path.removeprefix("/c/").split("/")[0]
        if _valid(_CUSTOM_NAME, ident):
            return SourceUrlResolution(
                SourceRef(
                    kind=SourceKind.CHANNEL,
                    external_id=f"c/{ident}",
                    canonical_url=f"https://www.youtube.com/c/{ident}",
                )
            )
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "Nome personalizado inválido")

    if path.startswith("/user/"):
        ident = path.removeprefix("/user/").split("/")[0]
        if _valid(_CUSTOM_NAME, ident):
            return SourceUrlResolution(
                SourceRef(
                    kind=SourceKind.CHANNEL,
                    external_id=f"user/{ident}",
                    canonical_url=f"https://www.youtube.com/user/{ident}",
                )
            )
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "Nome de usuário inválido")

    if path.startswith(("/shorts/", "/live/", "/embed/")):
        ident = path.split("/", 2)[2]
        if _valid(_VIDEO_ID, ident):
            return _video_resolution(ident, _query_identifier(query, "list", _PLAYLIST_ID))
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "ID de vídeo inválido")

    raise SourceUrlError(VideoUrlErrorCode.UNSUPPORTED, "URL não suportada para esta etapa")


def _video_resolution(video_id: str, playlist_id: str | None) -> SourceUrlResolution:
    source = SourceRef(
        kind=SourceKind.VIDEO,
        external_id=video_id,
        canonical_url=f"https://www.youtube.com/watch?v={video_id}",
    )
    playlist = _playlist_ref(playlist_id) if playlist_id is not None else None
    return SourceUrlResolution(source=source, playlist_context=playlist)


def _playlist_ref(playlist_id: str) -> SourceRef:
    return SourceRef(
        kind=SourceKind.PLAYLIST,
        external_id=playlist_id,
        canonical_url=f"https://www.youtube.com/playlist?list={playlist_id}",
    )


def _query_identifier(query: dict[str, list[str]], key: str, pattern: str) -> str | None:
    """Return one unambiguous valid identifier; reject repeated routing keys."""
    values = query.get(key, [])
    if len(values) > 1:
        raise SourceUrlError(VideoUrlErrorCode.INVALID, f"parâmetro {key} repetido")
    return values[0] if len(values) == 1 and _valid(pattern, values[0]) else None


def _valid(pattern: str, value: str) -> bool:
    return bool(value) and fullmatch(pattern, value, flags=ASCII) is not None


def _safe_split(raw: str) -> tuple[str, str, dict[str, list[str]]] | None:
    """Apply the allow-list and return ``(host, path, query)``."""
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
        port = parts.port
    except ValueError as exc:
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "URL inválida") from exc
    if parts.username is not None or parts.password is not None or port not in (None, 80, 443):
        raise SourceUrlError(VideoUrlErrorCode.INVALID, "URL contém credenciais ou porta inválida")
    if parts.scheme not in {"http", "https"}:
        raise SourceUrlError(VideoUrlErrorCode.UNSUPPORTED, "esquema não suportado")
    host = (parts.hostname or "").lower()
    if host not in _HOSTS:
        raise SourceUrlError(VideoUrlErrorCode.UNSUPPORTED, "domínio ou esquema não suportado")
    return host, parts.path, parse_qs(parts.query, keep_blank_values=True)


__all__ = [
    "SourceKind",
    "SourceRef",
    "SourceUrlError",
    "SourceUrlResolution",
    "VideoUrl",
    "VideoUrlErrorCode",
    "classify",
    "parse",
    "resolve",
]

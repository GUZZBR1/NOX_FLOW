from __future__ import annotations

from urllib.parse import parse_qs, urlparse

from noxflow_probe.models import Classification, SourceKind

_YOUTUBE_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}


def classify_url(raw_url: str) -> Classification:
    value = raw_url.strip()
    try:
        parsed = urlparse(value)
    except ValueError:
        return Classification(SourceKind.INVALID, None, "URL malformada")
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return Classification(SourceKind.INVALID, None, "URL absoluta HTTP(S) obrigatoria")
    host = parsed.hostname.lower() if parsed.hostname else ""
    path = parsed.path.rstrip("/")
    query = parse_qs(parsed.query)
    normalized = parsed.geturl()
    if host == "youtu.be":
        if path and path != "/":
            return Classification(SourceKind.VIDEO, normalized, "URL curta de video")
        return Classification(SourceKind.INVALID, normalized, "ID de video ausente")
    if host not in _YOUTUBE_HOSTS:
        return Classification(SourceKind.UNSUPPORTED, normalized, "Dominio nao suportado")
    if path == "/watch" and query.get("v"):
        if query.get("list"):
            return Classification(
                SourceKind.AMBIGUOUS,
                normalized,
                "Video pertencente a playlist; metadados devem confirmar a intencao",
                True,
            )
        return Classification(SourceKind.VIDEO, normalized, "Pagina watch com ID")
    if path == "/playlist" and query.get("list"):
        return Classification(SourceKind.PLAYLIST, normalized, "Pagina de playlist")
    parts = [part for part in path.split("/") if part]
    if parts and (parts[0] in {"channel", "c", "user"} or parts[0].startswith("@")):
        return Classification(SourceKind.CHANNEL, normalized, "Pagina de canal")
    if len(parts) >= 2 and parts[0] in {"shorts", "live", "embed"}:
        return Classification(SourceKind.VIDEO, normalized, f"Pagina de video /{parts[0]}")
    return Classification(
        SourceKind.AMBIGUOUS, normalized, "Confirmacao por metadados necessaria", True
    )


def confirm_kind(info: dict[str, object], fallback: Classification) -> Classification:
    extractor = str(info.get("extractor_key", "")).lower()
    info_type = str(info.get("_type", "")).lower()
    webpage = str(info.get("webpage_url", ""))
    if info_type in {"playlist", "multi_video"}:
        kind = (
            SourceKind.CHANNEL if "channel" in extractor or "/@" in webpage else SourceKind.PLAYLIST
        )
        return Classification(kind, fallback.normalized_url, "Tipo confirmado pelos metadados")
    if info.get("id") and (info.get("duration") is not None or info_type == "video"):
        return Classification(
            SourceKind.VIDEO, fallback.normalized_url, "Tipo confirmado pelos metadados"
        )
    return fallback

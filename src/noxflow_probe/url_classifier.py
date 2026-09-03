from __future__ import annotations

from noxflow.domain.source_url import SourceUrlError, VideoUrlErrorCode, resolve
from noxflow_probe.models import Classification, SourceKind


def classify_url(raw_url: str) -> Classification:
    """Adapt the domain's canonical URL policy to the probe contract."""
    try:
        decision = resolve(raw_url)
    except SourceUrlError as exc:
        kind = (
            SourceKind.UNSUPPORTED
            if exc.code is VideoUrlErrorCode.UNSUPPORTED
            else SourceKind.INVALID
        )
        return Classification(kind, None, str(exc))
    return Classification(
        SourceKind(decision.kind.value),
        decision.source.canonical_url,
        "Tipo determinado pela politica canonica de URL",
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

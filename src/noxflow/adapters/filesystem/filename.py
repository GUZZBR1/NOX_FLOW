from __future__ import annotations

import hashlib
import re
import unicodedata
from datetime import date
from pathlib import Path

_INVALID_FILENAME_CHARACTERS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_SAFE_EXTENSION = re.compile(r"[a-z0-9]+")
_REPEATED_WHITESPACE = re.compile(r"\s+")
_WINDOWS_RESERVED_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{index}" for index in range(1, 10)),
    *(f"LPT{index}" for index in range(1, 10)),
}


def _truncate_utf8(value: str, max_bytes: int) -> str:
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value
    return encoded[:max_bytes].decode("utf-8", errors="ignore")


def sanitize_filename(value: str, *, fallback: str = "sem-titulo", max_bytes: int = 180) -> str:
    """Return one portable path component without changing textual artifact content."""

    if max_bytes <= 0:
        raise ValueError("max_bytes must be positive")
    safe_fallback = unicodedata.normalize("NFC", fallback)
    safe_fallback = _INVALID_FILENAME_CHARACTERS.sub("_", safe_fallback)
    safe_fallback = _REPEATED_WHITESPACE.sub(" ", safe_fallback).strip(" .")
    if safe_fallback in {"", ".", ".."}:
        safe_fallback = "sem-titulo"
    if safe_fallback.split(".", 1)[0].upper() in _WINDOWS_RESERVED_NAMES:
        safe_fallback = f"_{safe_fallback}"
    safe_fallback = _truncate_utf8(safe_fallback, max_bytes).rstrip(" .")
    if not safe_fallback:
        safe_fallback = _truncate_utf8("arquivo", max_bytes) or "a"

    normalized = unicodedata.normalize("NFC", value)
    sanitized = _INVALID_FILENAME_CHARACTERS.sub("_", normalized)
    sanitized = _REPEATED_WHITESPACE.sub(" ", sanitized).strip(" .")
    if sanitized in {"", ".", ".."}:
        sanitized = safe_fallback
    if sanitized.split(".", 1)[0].upper() in _WINDOWS_RESERVED_NAMES:
        sanitized = f"_{sanitized}"
    sanitized = _truncate_utf8(sanitized, max_bytes).rstrip(" .")
    return sanitized or safe_fallback


def sanitize_video_id(video_id: str) -> str:
    normalized = unicodedata.normalize("NFC", video_id).strip()
    sanitized = sanitize_filename(normalized, fallback="video", max_bytes=64)
    if sanitized == normalized and "/" not in normalized and "\\" not in normalized:
        return sanitized
    digest = hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:8]
    base = _truncate_utf8(sanitized, 54).rstrip(" .-") or "video"
    return f"{base}-{digest}"


def build_transcript_filename(
    *,
    title: str,
    video_id: str,
    track_type: str,
    schema_version: str,
    extension: str,
    collision_index: int | None = None,
) -> str:
    if _SAFE_EXTENSION.fullmatch(extension) is None or len(extension) > 16:
        raise ValueError("the transcript extension must be a safe lowercase token")
    if collision_index is not None and not 2 <= collision_index <= 9_999:
        raise ValueError("the collision index must be between 2 and 9999")
    safe_id = sanitize_video_id(video_id)
    safe_track = sanitize_filename(track_type, fallback="track", max_bytes=24)
    safe_schema = sanitize_filename(schema_version, fallback="schema", max_bytes=32)
    collision = "" if collision_index is None else f" ({collision_index})"
    suffix = f" [{safe_id}] [{safe_track}-{safe_schema}]{collision}.{extension}"
    title_budget = max(16, 240 - len(suffix.encode("utf-8")))
    safe_title = sanitize_filename(title, max_bytes=title_budget)
    filename = f"{safe_title}{suffix}"
    if Path(filename).name != filename:
        raise ValueError("the generated transcript filename is not a path component")
    return filename


def build_media_filename(
    *,
    title: str,
    video_id: str,
    extension: str,
    upload_date: date | None = None,
    collision_index: int | None = None,
) -> str:
    """Build one portable media filename whose identity never depends on its title."""

    if _SAFE_EXTENSION.fullmatch(extension) is None or len(extension) > 16:
        raise ValueError("the media extension must be a safe lowercase token")
    if collision_index is not None and not 2 <= collision_index <= 9_999:
        raise ValueError("the collision index must be between 2 and 9999")
    safe_id = sanitize_video_id(video_id)
    prefix = "" if upload_date is None else f"{upload_date.isoformat()} - "
    collision = "" if collision_index is None else f" ({collision_index})"
    suffix = f" [{safe_id}]{collision}.{extension}"
    title_budget = max(16, 240 - len((prefix + suffix).encode("utf-8")))
    safe_title = sanitize_filename(title, max_bytes=title_budget)
    filename = f"{prefix}{safe_title}{suffix}"
    if Path(filename).name != filename:
        raise ValueError("the generated media filename is not a path component")
    return filename

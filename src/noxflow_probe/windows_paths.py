from __future__ import annotations

import hashlib
import re
from pathlib import Path

_INVALID = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def sanitize_filename(
    title: str, *, extension: str = "", media_id: str = "", max_length: int = 180
) -> str:
    ext = extension if not extension or extension.startswith(".") else f".{extension}"
    cleaned = _INVALID.sub("_", title).strip().rstrip(". ")
    cleaned = re.sub(r"\s+", " ", cleaned)
    if not cleaned:
        cleaned = "sem-titulo"
    if cleaned.split(".", 1)[0].upper() in _RESERVED:
        cleaned = f"_{cleaned}"
    room = max(1, max_length - _utf16_units(ext))
    if _utf16_units(cleaned) > room:
        stable = _stable_suffix(media_id or title)
        prefix_room = max(1, room - _utf16_units(stable) - 1)
        cleaned = f"{_truncate_utf16(cleaned, prefix_room).rstrip('. ')}-{stable}"
    return f"{cleaned}{ext}"


def unique_filename(directory: Path, filename: str, *, media_id: str = "") -> str:
    candidate = directory / filename
    if not candidate.exists():
        return filename
    path = Path(filename)
    suffix = _stable_suffix(media_id or filename)
    first = f"{path.stem}-{suffix}{path.suffix}"
    if not (directory / first).exists():
        return first
    counter = 2
    while (directory / f"{path.stem}-{suffix}-{counter}{path.suffix}").exists():
        counter += 1
    return f"{path.stem}-{suffix}-{counter}{path.suffix}"


def _stable_suffix(value: str) -> str:
    safe_id = re.sub(r"[^A-Za-z0-9_-]", "", value)[-10:]
    return safe_id or hashlib.sha256(value.encode("utf-8")).hexdigest()[:10]


def _utf16_units(value: str) -> int:
    return len(value.encode("utf-16-le")) // 2


def _truncate_utf16(value: str, limit: int) -> str:
    result: list[str] = []
    used = 0
    for character in value:
        units = _utf16_units(character)
        if used + units > limit:
            break
        result.append(character)
        used += units
    return "".join(result)

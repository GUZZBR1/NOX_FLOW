from __future__ import annotations

import importlib
from collections.abc import Mapping
from typing import Any, Protocol, cast

from noxflow_probe.models import JsonValue
from noxflow_probe.ytdlp_support import QuietYtdlpLogger


class YoutubeDLLike(Protocol):
    def __enter__(self) -> YoutubeDLLike: ...
    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None: ...
    def extract_info(self, url: str, *, download: bool) -> dict[str, Any]: ...


def extract_info(url: str, *, flat: bool = False, playlist_end: int = 20) -> dict[str, Any]:
    module = importlib.import_module("yt_dlp")
    factory = cast(Any, module).YoutubeDL
    options: dict[str, object] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": "in_playlist" if flat else False,
        "playlistend": playlist_end,
        "noplaylist": False,
        "logger": QuietYtdlpLogger(),
    }
    with cast(YoutubeDLLike, factory(options)) as ydl:
        return ydl.extract_info(url, download=False)


def summarize_info(info: Mapping[str, Any]) -> dict[str, JsonValue]:
    entries = info.get("entries")
    known_items = len(entries) if isinstance(entries, list) else info.get("playlist_count")
    formats = info.get("formats")
    return {
        "type": str(info.get("_type", "video")),
        "id": _text(info.get("id")),
        "title": _text(info.get("title")),
        "channel": _text(info.get("channel") or info.get("uploader")),
        "channel_id": _text(info.get("channel_id") or info.get("uploader_id")),
        "duration_seconds": _number(info.get("duration")),
        "upload_date": _text(info.get("upload_date") or info.get("release_date")),
        "thumbnail": _text(info.get("thumbnail")),
        "canonical_url": _text(info.get("webpage_url") or info.get("original_url")),
        "known_items": _number(known_items),
        "availability": _text(info.get("availability")),
        "live_status": _text(info.get("live_status")),
        "license": _text(info.get("license")),
        "format_count": len(formats) if isinstance(formats, list) else 0,
        "manual_subtitle_languages": _language_keys(info.get("subtitles")),
        "automatic_subtitle_languages": _language_keys(info.get("automatic_captions")),
        "estimated_size_bytes": _estimated_size(formats),
        "size_is_approximate": True,
    }


def list_formats(info: Mapping[str, Any]) -> list[dict[str, JsonValue]]:
    raw_formats = info.get("formats")
    if not isinstance(raw_formats, list):
        return []
    results: list[dict[str, JsonValue]] = []
    for raw in raw_formats:
        if not isinstance(raw, Mapping):
            continue
        results.append(
            {
                "format_id": _text(raw.get("format_id")),
                "extension": _text(raw.get("ext")),
                "resolution": _text(raw.get("resolution")),
                "width": _number(raw.get("width")),
                "height": _number(raw.get("height")),
                "fps": _number(raw.get("fps")),
                "video_codec": _text(raw.get("vcodec")),
                "audio_codec": _text(raw.get("acodec")),
                "hdr": _text(raw.get("dynamic_range")),
                "filesize": _number(raw.get("filesize")),
                "filesize_approx": _number(raw.get("filesize_approx")),
            }
        )
    return results


def _language_keys(value: object) -> list[JsonValue]:
    if not isinstance(value, Mapping):
        return []
    languages: list[JsonValue] = [str(key) for key in value]
    return sorted(languages, key=str)


def _estimated_size(value: object) -> int | float | None:
    if not isinstance(value, list):
        return None
    sizes = []
    for item in value:
        if isinstance(item, Mapping):
            size = item.get("filesize") or item.get("filesize_approx")
            if isinstance(size, (int, float)) and not isinstance(size, bool):
                sizes.append(size)
    return max(sizes, default=None)


def _text(value: object) -> str | None:
    return str(value) if value is not None else None


def _number(value: object) -> int | float | None:
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None

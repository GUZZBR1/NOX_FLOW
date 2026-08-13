from __future__ import annotations

import importlib
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any, cast

from noxflow_probe.models import SubtitleKind, SubtitleTrack
from noxflow_probe.windows_paths import sanitize_filename, unique_filename
from noxflow_probe.ytdlp_support import QuietYtdlpLogger


def list_subtitles(info: Mapping[str, Any]) -> list[SubtitleTrack]:
    tracks: list[SubtitleTrack] = []
    tracks.extend(_tracks(info.get("subtitles"), SubtitleKind.MANUAL))
    tracks.extend(_tracks(info.get("automatic_captions"), SubtitleKind.AUTOMATIC))
    return tracks


def _tracks(raw: object, kind: SubtitleKind) -> list[SubtitleTrack]:
    if not isinstance(raw, Mapping):
        return []
    tracks = []
    for language, variants in raw.items():
        if str(language) == "live_chat" or not isinstance(variants, list):
            continue
        formats = tuple(
            str(variant.get("ext"))
            for variant in variants
            if isinstance(variant, Mapping) and variant.get("ext")
        )
        tracks.append(SubtitleTrack(str(language), kind, formats))
    return tracks


def download_subtitle(
    url: str, output_dir: Path, language: str, *, automatic: bool, subtitle_format: str = "vtt"
) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    staging = output_dir / ".partial" / "subtitles"
    staging.mkdir(parents=True, exist_ok=True)
    before = set(staging.iterdir())
    module = importlib.import_module("yt_dlp")
    factory = cast(Any, module).YoutubeDL
    options: dict[str, object] = {
        "paths": {"home": str(staging)},
        "outtmpl": {"default": "%(id)s.%(ext)s"},
        "skip_download": True,
        "writesubtitles": not automatic,
        "writeautomaticsub": automatic,
        "subtitleslangs": [language],
        "subtitlesformat": subtitle_format,
        "quiet": True,
        "logger": QuietYtdlpLogger(),
    }
    with factory(options) as ydl:
        info = cast(dict[str, Any], ydl.extract_info(url, download=True))
    created = sorted(set(staging.iterdir()) - before)
    subtitles = [path for path in created if path.is_file() and f".{language}." in path.name]
    if not subtitles:
        raise RuntimeError("a legenda solicitada nao foi produzida")
    from noxflow_probe.validation import validate_subtitle

    final_paths: list[Path] = []
    for subtitle in subtitles:
        validation = validate_subtitle(subtitle)
        if not validation.valid:
            raise RuntimeError(f"legenda temporaria reprovada: {validation.errors}")
        title = str(info.get("title") or "sem-titulo")
        media_id = str(info.get("id") or "")
        final_name = sanitize_filename(
            f"{title} [{language}]", extension=subtitle.suffix, media_id=media_id
        )
        final_name = unique_filename(output_dir, final_name, media_id=media_id)
        final_path = output_dir / final_name
        shutil.move(str(subtitle), final_path)
        final_paths.append(final_path)
    return final_paths

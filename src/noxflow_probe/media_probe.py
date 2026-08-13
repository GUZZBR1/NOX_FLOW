from __future__ import annotations

import importlib
import shutil
from pathlib import Path
from typing import Any, cast

from noxflow_probe.windows_paths import sanitize_filename, unique_filename
from noxflow_probe.ytdlp_support import QuietYtdlpLogger


def video_format_selector(max_height: int = 1080, selection: str = "best") -> str:
    limit = f"[height<={max_height}]"
    if selection == "progressive":
        return f"best{limit}[vcodec!=none][acodec!=none]"
    if selection == "separate":
        return f"bestvideo{limit}+bestaudio"
    if selection != "best":
        raise ValueError("selection deve ser best, progressive ou separate")
    return (
        f"bestvideo{limit}[vcodec^=avc1]+bestaudio[acodec^=mp4a]/"
        f"best{limit}[ext=mp4]/bestvideo{limit}+bestaudio/best{limit}"
    )


def download_video(
    url: str,
    output_dir: Path,
    *,
    max_height: int = 1080,
    selection: str = "best",
    limit_rate_kib: int | None = None,
) -> list[Path]:
    staging = output_dir / ".partial" / "video"
    options: dict[str, object] = {
        "paths": {"home": str(staging), "temp": str(staging)},
        "outtmpl": {"default": "%(id)s.%(ext)s"},
        "format": video_format_selector(max_height, selection),
        "merge_output_format": "mp4/mkv",
        "continuedl": True,
        "nopart": False,
        "quiet": True,
        "logger": QuietYtdlpLogger(),
    }
    if limit_rate_kib is not None:
        if limit_rate_kib <= 0:
            raise ValueError("limit_rate_kib deve ser positivo")
        options["ratelimit"] = limit_rate_kib * 1024
    return _download(url, output_dir, options, "video", max_height=max_height)


def download_mp3(url: str, output_dir: Path, bitrate: int) -> list[Path]:
    if bitrate not in {128, 192, 256, 320}:
        raise ValueError("bitrate deve ser 128, 192, 256 ou 320")
    staging = output_dir / ".partial" / f"mp3-{bitrate}"
    options: dict[str, object] = {
        "paths": {"home": str(staging), "temp": str(staging)},
        "outtmpl": {"default": "%(id)s.%(ext)s"},
        "format": "bestaudio/best",
        "continuedl": True,
        "writethumbnail": True,
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": str(bitrate),
            },
            {"key": "FFmpegMetadata", "add_metadata": True},
            {"key": "EmbedThumbnail", "already_have_thumbnail": False},
        ],
        "quiet": True,
        "logger": QuietYtdlpLogger(),
    }
    return _download(url, output_dir, options, "mp3", bitrate=bitrate)


def _download(
    url: str,
    output_dir: Path,
    options: dict[str, object],
    media_type: str,
    *,
    max_height: int | None = None,
    bitrate: int | None = None,
) -> list[Path]:
    output_dir.mkdir(parents=True, exist_ok=True)
    paths = options.get("paths")
    if not isinstance(paths, dict) or not isinstance(paths.get("home"), str):
        raise ValueError("diretorio temporario nao configurado")
    staging = Path(paths["home"])
    staging.mkdir(parents=True, exist_ok=True)
    module = importlib.import_module("yt_dlp")
    factory = cast(Any, module).YoutubeDL
    with factory(options) as ydl:
        info = cast(dict[str, Any], ydl.extract_info(url, download=True))
    suffix = ".mp3" if media_type == "mp3" else None
    candidates = [
        path
        for path in staging.iterdir()
        if path.is_file()
        and not path.name.endswith((".part", ".ytdl"))
        and (suffix is None or path.suffix.lower() == suffix)
        and path.suffix.lower() not in {".jpg", ".jpeg", ".png", ".webp"}
    ]
    if not candidates:
        raise RuntimeError("yt-dlp terminou sem produzir arquivo de midia validavel")
    candidate = max(candidates, key=lambda path: path.stat().st_mtime_ns)
    from noxflow_probe.validation import validate_media

    validation = validate_media(
        candidate, media_type, expected_max_height=max_height, expected_bitrate_kbps=bitrate
    )
    if not validation.valid:
        raise RuntimeError(f"arquivo temporario reprovado na validacao: {validation.errors}")
    title = str(info.get("title") or "sem-titulo")
    media_id = str(info.get("id") or "")
    final_name = sanitize_filename(
        title, extension=candidate.suffix, media_id=media_id, max_length=180
    )
    final_name = unique_filename(output_dir, final_name, media_id=media_id)
    final_path = output_dir / final_name
    shutil.move(str(candidate), final_path)
    return [final_path]


def build_ffmpeg_merge_args(ffmpeg: str, video: Path, audio: Path, output: Path) -> list[str]:
    return [ffmpeg, "-nostdin", "-y", "-i", str(video), "-i", str(audio), "-c", "copy", str(output)]


def build_ffprobe_args(ffprobe: str, path: Path) -> list[str]:
    return [ffprobe, "-v", "error", "-show_format", "-show_streams", "-of", "json", str(path)]

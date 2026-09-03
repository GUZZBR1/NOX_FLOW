from __future__ import annotations

import importlib
import platform
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from noxflow_probe.models import JsonValue


def _binary_info(name: str) -> dict[str, JsonValue]:
    location = shutil.which(name)
    result: dict[str, JsonValue] = {"location": location, "executable": False, "version": None}
    if location is None:
        return result
    try:
        completed = subprocess.run(
            [location, "-version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as error:
        result["error"] = str(error)
        return result
    output = completed.stdout or completed.stderr
    result["executable"] = completed.returncode == 0
    result["version"] = output.splitlines()[0] if output else None
    return result


def collect_diagnostics(output_dir: Path) -> dict[str, JsonValue]:
    output_dir.mkdir(parents=True, exist_ok=True)
    usage = shutil.disk_usage(output_dir)
    try:
        module = importlib.import_module("yt_dlp.version")
        ytdlp_version = str(getattr(module, "__version__", "desconhecida"))
    except ImportError:
        ytdlp_version = None
    ffmpeg = _binary_info("ffmpeg")
    ffprobe = _binary_info("ffprobe")
    ok = ytdlp_version is not None and bool(ffmpeg["executable"]) and bool(ffprobe["executable"])
    return {
        "ok": ok,
        "python": sys.version.split()[0],
        "python_executable": sys.executable,
        "platform": platform.platform(),
        "architecture": platform.machine(),
        "yt_dlp": ytdlp_version,
        "ffmpeg": ffmpeg,
        "ffprobe": ffprobe,
        "temporary_directory": tempfile.gettempdir(),
        "output_directory": str(output_dir.resolve()),
        "free_bytes": usage.free,
    }

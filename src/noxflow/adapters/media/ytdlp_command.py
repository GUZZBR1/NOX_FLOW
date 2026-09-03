from __future__ import annotations

import sys
from pathlib import Path

_HELPER_RELATIVE_PATH = Path("tools") / "yt-dlp" / "yt-dlp.exe"


def ytdlp_command() -> list[str]:
    """Return the yt-dlp command for source and frozen distributions."""
    if not getattr(sys, "frozen", False):
        return [sys.executable, "-m", "yt_dlp"]
    return [str(Path(sys.executable).resolve().parent / _HELPER_RELATIVE_PATH)]


def ytdlp_helper_path() -> Path | None:
    """Return the bundled helper path, or ``None`` while running from source."""
    if not getattr(sys, "frozen", False):
        return None
    return Path(ytdlp_command()[0])

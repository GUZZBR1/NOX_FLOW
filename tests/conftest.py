import os
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


@pytest.fixture(scope="session")
def ffmpeg_tools() -> tuple[Path, Path]:
    """Use the controlled M5 binaries; local media tests never depend on the network."""
    ffmpeg = Path(os.environ.get("NOXFLOW_TEST_FFMPEG", "/tmp/noxflow-ffmpeg/ffmpeg"))
    ffprobe = Path(os.environ.get("NOXFLOW_TEST_FFPROBE", "/tmp/noxflow-ffmpeg/ffprobe"))
    if not (ffmpeg.is_file() and os.access(ffmpeg, os.X_OK)):
        pytest.skip(f"controlled FFmpeg unavailable at {ffmpeg}")
    if not (ffprobe.is_file() and os.access(ffprobe, os.X_OK)):
        pytest.skip(f"controlled ffprobe unavailable at {ffprobe}")
    return ffmpeg, ffprobe

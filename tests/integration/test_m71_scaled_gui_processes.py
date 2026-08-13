"""M7.1 scaled-process GUI evidence; physical display validation remains manual."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PROBE = Path(__file__).parents[1] / "manual" / "m71_gui_probe.py"


@pytest.mark.parametrize("scale", (1.0, 1.25, 1.5, 1.75))
def test_gui_essentials_fit_or_are_scroll_reachable_in_scaled_process(scale: float) -> None:
    environment = os.environ.copy()
    environment["QT_QPA_PLATFORM"] = "offscreen"
    completed = subprocess.run(
        [
            sys.executable,
            str(PROBE),
            "--scale",
            str(scale),
            "--physical-width",
            "1024",
            "--physical-height",
            "640",
        ],
        check=False,
        capture_output=True,
        text=True,
        timeout=30,
        env=environment,
    )
    assert completed.stdout, completed.stderr
    result = json.loads(completed.stdout.splitlines()[-1])
    assert completed.returncode == 0, result
    assert result["details"]["device_pixel_ratio"] == scale

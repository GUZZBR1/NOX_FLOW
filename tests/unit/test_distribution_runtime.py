from __future__ import annotations

import sys
from pathlib import Path

import pytest

from noxflow.adapters.media.ytdlp_command import ytdlp_command, ytdlp_helper_path


def test_ytdlp_command_uses_python_module_in_source_mode(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delattr(sys, "frozen", raising=False)

    assert ytdlp_command() == [sys.executable, "-m", "yt_dlp"]
    assert ytdlp_helper_path() is None


def test_ytdlp_command_uses_bundled_helper_in_frozen_mode(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    executable = tmp_path / "pasta com espaço" / "NoxFlow.exe"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(executable))

    expected = executable.parent / "tools" / "yt-dlp" / "yt-dlp.exe"
    assert ytdlp_command() == [str(expected.resolve())]
    assert ytdlp_helper_path() == expected.resolve()
    assert ytdlp_command()[0] != str(executable)

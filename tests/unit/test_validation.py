import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from noxflow_probe import diagnostics
from noxflow_probe.validation import validate_media, validate_subtitle


def test_validates_utf8_vtt_structurally(tmp_path: Path) -> None:
    subtitle = tmp_path / "legenda.vtt"
    subtitle.write_text("WEBVTT\n\n00:00.000 --> 00:01.000\nOlá, ação!\n", encoding="utf-8")
    result = validate_subtitle(subtitle)
    assert result.valid
    assert result.checks["utf8"]


def test_rejects_empty_subtitle(tmp_path: Path) -> None:
    subtitle = tmp_path / "empty.vtt"
    subtitle.touch()
    result = validate_subtitle(subtitle)
    assert not result.valid
    assert not result.checks["non_empty"]


def test_media_probe_decodes_ffprobe_as_utf8_independent_of_windows_codepage(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    media = tmp_path / "Ação 日本語.mp3"
    media.write_bytes(b"media")
    seen: dict[str, object] = {}

    def run(*args: object, **kwargs: object) -> SimpleNamespace:
        seen.update(kwargs)
        return SimpleNamespace(
            returncode=0,
            stdout='{"format":{"duration":"1"},"streams":[]}',
            stderr="",
        )

    monkeypatch.setattr("noxflow_probe.validation.shutil.which", lambda _name: "ffprobe")
    monkeypatch.setattr(subprocess, "run", run)

    validate_media(media, "mp3")

    assert seen["encoding"] == "utf-8"
    assert seen["errors"] == "replace"


def test_diagnostics_decodes_tool_output_as_utf8_with_replacement(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}

    def run(*args: object, **kwargs: object) -> SimpleNamespace:
        seen.update(kwargs)
        return SimpleNamespace(returncode=0, stdout="ffmpeg version ç\n", stderr="")

    monkeypatch.setattr("noxflow_probe.diagnostics.shutil.which", lambda _name: "ffmpeg")
    monkeypatch.setattr(subprocess, "run", run)

    result = diagnostics._binary_info("ffmpeg")

    assert result["version"] == "ffmpeg version ç"
    assert seen["encoding"] == "utf-8"
    assert seen["errors"] == "replace"

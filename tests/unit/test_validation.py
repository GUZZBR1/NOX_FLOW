from pathlib import Path

from noxflow_probe.validation import validate_subtitle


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

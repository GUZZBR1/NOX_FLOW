from __future__ import annotations

import importlib
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from noxflow_probe import media_probe
from noxflow_probe import validation as validation_module
from noxflow_probe.models import ValidationResult


class FakeYdl:
    def __init__(self, options: dict[str, object], *, interrupt: bool = False) -> None:
        self.options = options
        self.interrupt = interrupt

    def __enter__(self) -> FakeYdl:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        return None

    def extract_info(self, url: str, *, download: bool) -> dict[str, Any]:
        paths = self.options["paths"]
        assert isinstance(paths, dict)
        home = Path(str(paths["home"]))
        home.mkdir(parents=True, exist_ok=True)
        if self.interrupt:
            (home / "abc.mp4.part").write_bytes(b"partial")
            raise KeyboardInterrupt
        (home / "abc.mp4").write_bytes(b"media")
        return {"id": "abc", "title": "Título: teste"}


def test_publishes_sanitized_name_only_after_validation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        importlib,
        "import_module",
        lambda name: SimpleNamespace(YoutubeDL=lambda options: FakeYdl(options)),
    )
    monkeypatch.setattr(
        validation_module,
        "validate_media",
        lambda path, media_type, **kwargs: ValidationResult(
            True, media_type, str(path), {"ok": True}
        ),
    )
    created = media_probe.download_video("https://youtube.invalid/video", tmp_path)
    assert created == [tmp_path / "Título_ teste.mp4"]
    assert created[0].read_bytes() == b"media"


def test_interruption_preserves_partial_without_false_final(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        importlib,
        "import_module",
        lambda name: SimpleNamespace(YoutubeDL=lambda options: FakeYdl(options, interrupt=True)),
    )
    with pytest.raises(KeyboardInterrupt):
        media_probe.download_video("https://youtube.invalid/video", tmp_path)
    assert (tmp_path / ".partial" / "video" / "abc.mp4.part").is_file()
    assert not any(path.is_file() for path in tmp_path.iterdir())

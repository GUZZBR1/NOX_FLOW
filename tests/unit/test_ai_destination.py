from __future__ import annotations

import json
from pathlib import Path

import pytest

import noxflow.bootstrap.music_ai as music_ai
from noxflow.adapters.filesystem.paths import FixedPathProvider


def test_ai_downloads_use_fixed_default_even_when_gui_config_sets_destination(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixed_default = tmp_path / "Musica" / "NoxFlow"
    provider = FixedPathProvider(tmp_path / "app")
    config_dir = tmp_path / "app" / "configuração"
    config_dir.mkdir(parents=True)
    (config_dir / "config.json").write_text(
        json.dumps({"destination": str(tmp_path / "destino-do-gui")}),
        encoding="utf-8",
    )
    monkeypatch.setattr(music_ai, "DEFAULT_AI_RESULTS", fixed_default)
    monkeypatch.setattr(music_ai, "QtPathProvider", lambda: provider)

    runtime = music_ai.build_music_runtime()
    try:
        assert runtime.results_root == fixed_default
    finally:
        runtime.close()


def test_explicit_path_provider_keeps_its_own_results_root(tmp_path: Path) -> None:
    provider = FixedPathProvider(tmp_path / "app")
    runtime = music_ai.build_music_runtime(provider)
    try:
        assert runtime.results_root == provider.resolve().results
    finally:
        runtime.close()


def test_default_destination_is_a_music_folder_not_the_gui_downloads_folder() -> None:
    assert Path.home() / "Music" / "NoxFlow" == music_ai.DEFAULT_AI_RESULTS

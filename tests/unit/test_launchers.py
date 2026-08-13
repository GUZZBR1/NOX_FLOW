from __future__ import annotations

import importlib
import importlib.metadata
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]

EXPECTED_ENTRY_POINTS = {
    ("console_scripts", "noxflow"): "noxflow.bootstrap.gui:main",
    ("console_scripts", "noxflow-diagnose"): "noxflow.bootstrap.diagnostic_cli:main",
    ("console_scripts", "noxflow-migrate"): "noxflow.bootstrap.migrate_cli:main",
    ("gui_scripts", "noxflow-gui"): "noxflow.bootstrap.gui:main",
}


def _declared_entry_points() -> dict[tuple[str, str], str]:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    return {
        **{("console_scripts", name): target for name, target in project["scripts"].items()},
        **{("gui_scripts", name): target for name, target in project["gui-scripts"].items()},
    }


def test_windows_launchers_are_declared_with_safe_python_targets() -> None:
    declared = _declared_entry_points()
    for key, expected in EXPECTED_ENTRY_POINTS.items():
        assert declared[key] == expected
        assert expected.count(":") == 1
        assert "/" not in expected
        assert "\\" not in expected


def test_launcher_targets_load_from_unicode_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    working_directory = tmp_path / "projeto com espaço e ação"
    working_directory.mkdir()
    monkeypatch.chdir(working_directory)

    for target in EXPECTED_ENTRY_POINTS.values():
        module_name, attribute = target.split(":", maxsplit=1)
        loaded = getattr(importlib.import_module(module_name), attribute)
        assert callable(loaded)


def test_installed_metadata_preserves_console_and_gui_groups() -> None:
    installed = {
        (entry.group, entry.name): entry.value
        for entry in importlib.metadata.distribution("noxflow").entry_points
    }
    for key, expected in EXPECTED_ENTRY_POINTS.items():
        assert installed[key] == expected

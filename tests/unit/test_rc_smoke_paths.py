from __future__ import annotations

import sys
from pathlib import Path

import pytest

from noxflow.adapters.filesystem.paths import FixedPathProvider
from noxflow.bootstrap.gui import _rc_smoke_path_provider


def test_rc_smoke_root_is_ignored_outside_frozen_runtime(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setenv("NOXFLOW_RC_SMOKE_ROOT", str(tmp_path))

    assert _rc_smoke_path_provider() is None


def test_rc_smoke_root_selects_isolated_paths_in_frozen_runtime(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    executable = tmp_path / "program" / "NoxFlow.exe"
    smoke_root = tmp_path / "perfil limpo ç"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(executable))
    monkeypatch.setenv("NOXFLOW_RC_SMOKE_ROOT", str(smoke_root))

    provider = _rc_smoke_path_provider()

    assert isinstance(provider, FixedPathProvider)
    assert provider.resolve().database == smoke_root / "dados" / "banco com espaço.sqlite3"


@pytest.mark.parametrize("value", ["relative", "."])
def test_rc_smoke_root_rejects_relative_paths(
    monkeypatch: pytest.MonkeyPatch, value: str, tmp_path: Path
) -> None:
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "program" / "NoxFlow.exe"))
    monkeypatch.setenv("NOXFLOW_RC_SMOKE_ROOT", value)

    with pytest.raises(RuntimeError, match="absolute"):
        _rc_smoke_path_provider()


def test_rc_smoke_root_rejects_program_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    program = tmp_path / "program"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(program / "NoxFlow.exe"))
    monkeypatch.setenv("NOXFLOW_RC_SMOKE_ROOT", str(program / "data"))

    with pytest.raises(RuntimeError, match="program directory"):
        _rc_smoke_path_provider()

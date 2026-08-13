from __future__ import annotations

import importlib
import io
import json
import sys
from pathlib import Path

import pytest
from PySide6.QtWidgets import QMessageBox

from noxflow.adapters.filesystem.logging import configure_logging
from noxflow.bootstrap import diagnostic_cli, migrate_cli
from noxflow.bootstrap.console import print_json
from noxflow.presentation import errors


def test_nonvisual_bootstrap_failure_is_safe_json(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def fail() -> object:
        configure_logging(tmp_path, "INFO")
        raise OSError("password=private-secret /home/alice/config")

    monkeypatch.setattr(diagnostic_cli, "build_foundation", fail)
    assert diagnostic_cli.main() == 2
    captured = capsys.readouterr()
    payload = json.loads(captured.out)
    assert payload["status"] == "error"
    assert "private-secret" not in captured.out
    assert "Traceback" not in captured.err
    log = (tmp_path / "noxflow.log").read_text(encoding="utf-8")
    assert "private-secret" not in log
    assert "alice" not in log
    assert "Falha durante a inicialização" in log


def test_nonvisual_collection_failure_is_safe_and_closes_foundation(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class FailingDiagnostics:
        def prepare(self) -> None:
            return None

        def execute(self) -> object:
            raise RuntimeError("authorization: Bearer secret")

    class FakeFoundation:
        def __init__(self) -> None:
            self.diagnostics = FailingDiagnostics()
            self.closed = False

        def close(self) -> None:
            self.closed = True

    foundation = FakeFoundation()
    monkeypatch.setattr(diagnostic_cli, "build_foundation", lambda: foundation)
    assert diagnostic_cli.main() == 2
    captured = capsys.readouterr()
    assert json.loads(captured.out)["status"] == "error"
    assert "Bearer secret" not in captured.out
    assert foundation.closed


def test_migration_cli_failure_is_safe_json(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(
        migrate_cli,
        "build_foundation",
        lambda: (_ for _ in ()).throw(RuntimeError("database private detail")),
    )
    assert migrate_cli.main() == 2
    captured = capsys.readouterr()
    assert json.loads(captured.out)["status"] == "error"
    assert "database private detail" not in captured.out
    assert "Traceback" not in captured.err


def test_importing_package_main_has_no_runtime_side_effect(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import noxflow.__main__ as package_main
    import noxflow.bootstrap.gui as gui

    monkeypatch.setattr(gui, "main", lambda: pytest.fail("GUI iniciou durante import"))
    importlib.reload(package_main)


def test_nonvisual_json_reconfigures_windows_style_stdout_to_utf8(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    buffer = io.BytesIO()
    stream = io.TextIOWrapper(buffer, encoding="cp1252")
    monkeypatch.setattr(sys, "stdout", stream)
    print_json({"title": "ação 🎬"})
    stream.flush()
    assert "ação 🎬" in buffer.getvalue().decode("utf-8")


def test_global_exception_handler_logs_detail_but_shows_safe_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    logged: dict[str, object] = {}
    shown: dict[str, str] = {}

    def capture_log(message: str, *, exc_info: tuple[object, object, object]) -> None:
        logged["message"] = message
        logged["exc_info"] = exc_info

    def capture_dialog(parent: object, title: str, message: str) -> object:
        del parent
        shown["title"] = title
        shown["message"] = message
        return object()

    monkeypatch.setattr(errors._LOGGER, "error", capture_log)
    monkeypatch.setattr(QMessageBox, "critical", capture_dialog)
    previous = sys.excepthook
    try:
        errors.install_exception_handler()
        failure = RuntimeError("token=technical-secret")
        sys.excepthook(RuntimeError, failure, None)
    finally:
        sys.excepthook = previous

    assert logged["exc_info"] == (RuntimeError, failure, None)
    assert shown["title"] == "Erro inesperado"
    assert "technical-secret" not in shown["message"]

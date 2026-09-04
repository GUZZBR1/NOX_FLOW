from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget
from pytestqt.qtbot import QtBot

from noxflow import __version__
from noxflow.adapters.filesystem.paths import FixedPathProvider
from noxflow.bootstrap.container import build_foundation
from noxflow.domain.diagnostics import (
    DatabaseDiagnostic,
    DiagnosticReport,
    PathDiagnostic,
    ToolDiagnostic,
)
from noxflow.domain.enums import DiagnosticStatus
from noxflow.presentation.diagnostic_dialog import DiagnosticDialog
from noxflow.presentation.main_window import MainWindow


def _click(qtbot: QtBot, widget: QWidget) -> None:
    qtbot.mouseClick(widget, Qt.MouseButton.LeftButton)  # type: ignore[no-untyped-call]


def _report() -> DiagnosticReport:
    return DiagnosticReport(
        status=DiagnosticStatus.APPROVED,
        app_version="0.2.0",
        python_version="3.12.13",
        python_architecture="64bit",
        operating_system="Windows 11",
        tools=(
            ToolDiagnostic("yt-dlp", True, "2026.07.04"),
            ToolDiagnostic("ffmpeg", True, "ffmpeg 9.0", "~/bin/ffmpeg"),
            ToolDiagnostic("ffprobe", True, "ffprobe 9.0", "~/bin/ffprobe"),
        ),
        database=DatabaseDiagnostic(True, "0001_m1_foundation", 1),
        paths=(PathDiagnostic("Dados", "~/NoxFlow"),),
    )


def test_main_window_opens_and_closes(qtbot: QtBot) -> None:
    window = MainWindow(_report, lambda: None)
    qtbot.addWidget(window)
    window.show()
    assert window.windowTitle() == f"NoxFlow {__version__}"
    visible_texts = {label.text() for label in window.findChildren(QLabel)}
    assert f"Versão {__version__}" in " ".join(visible_texts)
    button = window.findChild(QPushButton, "openDiagnostic")
    assert button is not None
    _click(qtbot, button)
    qtbot.waitUntil(lambda: window._dialog is not None and window._dialog.isVisible())
    assert window._dialog is not None
    first_dialog = window._dialog
    _click(qtbot, button)
    assert window._dialog is first_dialog
    window._dialog.close()
    window.close()
    assert not window.isVisible()


def test_diagnostic_runs_off_ui_thread_and_presents_result(qtbot: QtBot) -> None:
    release = threading.Event()
    worker_thread: list[int] = []

    def operation() -> DiagnosticReport:
        worker_thread.append(threading.get_ident())
        release.wait(1)
        return _report()

    dialog = DiagnosticDialog(operation, release.set)
    qtbot.addWidget(dialog)
    dialog.show()
    _click(qtbot, dialog.run_button)
    assert not dialog.run_button.isEnabled()
    dialog.setWindowTitle("UI ainda responsiva")
    assert dialog.windowTitle() == "UI ainda responsiva"
    release.set()
    qtbot.waitUntil(lambda: dialog.copy_button.isEnabled(), timeout=2_000)
    assert worker_thread[0] != threading.get_ident()
    assert "0001_m1_foundation" in dialog.output.toPlainText()


def test_copy_uses_sanitized_summary(qtbot: QtBot) -> None:
    dialog = DiagnosticDialog(_report, lambda: None)
    qtbot.addWidget(dialog)
    dialog.show()
    _click(qtbot, dialog.run_button)
    qtbot.waitUntil(lambda: dialog.copy_button.isEnabled(), timeout=2_000)
    _click(qtbot, dialog.copy_button)
    copied = QApplication.clipboard().text()
    assert "NoxFlow 0.2.0" in copied
    assert "C:\\Users\\" not in copied


def test_worker_exception_is_captured(qtbot: QtBot) -> None:
    def fail() -> DiagnosticReport:
        raise RuntimeError("technical secret")

    dialog = DiagnosticDialog(fail, lambda: None)
    qtbot.addWidget(dialog)
    dialog.show()
    _click(qtbot, dialog.run_button)
    qtbot.waitUntil(lambda: dialog.run_button.isEnabled(), timeout=2_000)
    assert dialog.status_label.text() == "Falha no diagnóstico"
    assert "technical secret" not in dialog.output.toPlainText()


def test_close_during_diagnostic_cancels_and_leaves_no_thread(qtbot: QtBot) -> None:
    cancelled = threading.Event()

    def operation() -> DiagnosticReport:
        cancelled.wait(2)
        return _report()

    dialog = DiagnosticDialog(operation, cancelled.set)
    qtbot.addWidget(dialog)
    dialog.show()
    _click(qtbot, dialog.run_button)
    thread = dialog._thread
    assert thread is not None and thread.isRunning()
    dialog.close()
    assert cancelled.is_set()
    qtbot.waitUntil(lambda: dialog._thread is None, timeout=2_000)
    qtbot.waitUntil(lambda: not dialog.isVisible(), timeout=2_000)


def test_closing_main_window_cancels_active_dialog_without_late_signal(qtbot: QtBot) -> None:
    cancelled = threading.Event()
    reports: list[object] = []

    def operation() -> DiagnosticReport:
        cancelled.wait(2)
        return _report()

    window = MainWindow(operation, cancelled.set)
    qtbot.addWidget(window)
    window.show()
    window.open_diagnostic()
    dialog = window._dialog
    assert dialog is not None
    dialog.diagnostic_completed.connect(reports.append)
    dialog.start_diagnostic()
    thread = dialog._thread
    assert thread is not None
    window.close()
    qtbot.wait(50)
    assert cancelled.is_set()
    try:
        running = thread.isRunning()
    except RuntimeError:
        running = False
    assert not running
    assert reports == []
    assert not window.isVisible()


def test_real_foundation_diagnostic_returns_through_worker(qtbot: QtBot, tmp_path: Path) -> None:
    foundation = build_foundation(FixedPathProvider(tmp_path / "fundação real com espaço"))
    dialog = DiagnosticDialog(
        foundation.diagnostics.execute,
        foundation.diagnostics.cancel,
        foundation.diagnostics.prepare,
    )
    qtbot.addWidget(dialog)
    try:
        dialog.show()
        _click(qtbot, dialog.run_button)
        qtbot.waitUntil(lambda: dialog.copy_button.isEnabled(), timeout=15_000)
        qtbot.waitUntil(lambda: dialog._thread is None, timeout=2_000)
        summary = dialog.output.toPlainText()
        assert "yt-dlp: 2026.08.19" in summary
        assert "revisão=0005_queue_technical_detail" in summary
    finally:
        dialog.close()
        foundation.close()

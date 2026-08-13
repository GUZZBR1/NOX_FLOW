from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from noxflow.adapters.filesystem.config_store import JsonConfigurationStore
from noxflow.application.settings import SettingsService
from noxflow.domain.diagnostics import (
    DatabaseDiagnostic,
    DiagnosticReport,
    PathDiagnostic,
    ToolDiagnostic,
)
from noxflow.domain.enums import DiagnosticStatus
from noxflow.presentation.diagnostics_page import DiagnosticsPage
from noxflow.presentation.settings_page import SettingsPage


def _report() -> DiagnosticReport:
    return DiagnosticReport(
        status=DiagnosticStatus.WARNING,
        app_version="0.6.0",
        python_version="3.12.0",
        python_architecture="64bit",
        operating_system="test",
        tools=(ToolDiagnostic("ffmpeg", False, detail="não encontrado no PATH"),),
        database=DatabaseDiagnostic(True, "0004_m6_queue", 4),
        paths=(PathDiagnostic("Resultados", "~/NoxFlow", 1024, True, True),),
        messages=("ffmpeg: conversão indisponível",),
    )


def test_settings_page_saves_destination_and_concurrency(qtbot: QtBot, tmp_path: Path) -> None:
    applied: list[int] = []
    service = SettingsService(
        JsonConfigurationStore(),
        tmp_path / "config.json",
        tmp_path / "default",
        applied.append,
    )
    page = SettingsPage(service)
    qtbot.addWidget(page)
    destination = tmp_path / "novo destino"
    page.destination_input.setText(str(destination))
    page.concurrency.setValue(4)
    qtbot.mouseClick(page.save_button, Qt.MouseButton.LeftButton)  # type: ignore[no-untyped-call]
    qtbot.waitUntil(lambda: page._thread is None)
    assert page.status_label.text().startswith("Configurações salvas.")
    assert service.load().destination == destination
    assert applied == [4]


def test_diagnostics_page_runs_copies_and_shows_bounded_logs(qtbot: QtBot) -> None:
    page = DiagnosticsPage(_report, lambda: None, recent_logs=lambda: "linha segura")
    qtbot.addWidget(page)
    qtbot.mouseClick(page.run_button, Qt.MouseButton.LeftButton)  # type: ignore[no-untyped-call]
    qtbot.waitUntil(lambda: page.copy_button.isEnabled(), timeout=2_000)
    assert "ffmpeg" in page.summary.toPlainText()
    qtbot.mouseClick(page.copy_button, Qt.MouseButton.LeftButton)  # type: ignore[no-untyped-call]
    assert "NoxFlow 0.6.0" in QApplication.clipboard().text()
    qtbot.mouseClick(page.logs_button, Qt.MouseButton.LeftButton)  # type: ignore[no-untyped-call]
    assert page.logs.toPlainText() == "linha segura"
    assert page.shutdown()

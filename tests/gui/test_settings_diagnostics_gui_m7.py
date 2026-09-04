from __future__ import annotations

import threading
import time
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QGroupBox, QLabel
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


def _report(status: DiagnosticStatus = DiagnosticStatus.WARNING) -> DiagnosticReport:
    return DiagnosticReport(
        status=status,
        app_version="0.6.0",
        python_version="3.12.0",
        python_architecture="64bit",
        operating_system="test",
        tools=(ToolDiagnostic("ffmpeg", False, detail="não encontrado no PATH"),),
        database=DatabaseDiagnostic(True, "0005_queue_technical_detail", 5),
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


def test_settings_page_groups_preferences_without_repeating_page_heading(
    qtbot: QtBot, tmp_path: Path
) -> None:
    service = SettingsService(
        JsonConfigurationStore(),
        tmp_path / "config.json",
        tmp_path / "default",
        lambda _value: None,
    )
    page = SettingsPage(service)
    qtbot.addWidget(page)

    assert [group.title() for group in page.findChildren(QGroupBox)] == [
        "Downloads e fila",
        "Mídia",
        "Legendas",
        "Aplicativo",
    ]
    assert "Configurações" not in {label.text() for label in page.findChildren(QLabel)}
    assert page.save_button.property("primary") is True


def test_diagnostics_page_runs_copies_and_shows_bounded_logs(qtbot: QtBot) -> None:
    page = DiagnosticsPage(_report, lambda: None, recent_logs=lambda: "linha segura")
    qtbot.addWidget(page)
    qtbot.mouseClick(page.run_button, Qt.MouseButton.LeftButton)  # type: ignore[no-untyped-call]
    qtbot.waitUntil(lambda: page.copy_button.isEnabled(), timeout=2_000)
    qtbot.waitUntil(lambda: page._thread is None)
    assert "ffmpeg" in page.summary.toPlainText()
    assert page.status_label.text() == "Estado geral: Atenção necessária"
    assert page.status_label.property("semantic") == "warning"
    qtbot.mouseClick(page.copy_button, Qt.MouseButton.LeftButton)  # type: ignore[no-untyped-call]
    assert "NoxFlow 0.6.0" in QApplication.clipboard().text()
    qtbot.mouseClick(page.logs_button, Qt.MouseButton.LeftButton)  # type: ignore[no-untyped-call]
    assert page.logs.toPlainText() == "linha segura"
    assert "Diagnóstico" not in {label.text() for label in page.findChildren(QLabel)}
    assert page.run_button.property("primary") is True
    assert page.shutdown()


@pytest.mark.parametrize(
    ("status", "label", "semantic"),
    (
        (DiagnosticStatus.APPROVED, "Estado geral: Tudo certo", "success"),
        (DiagnosticStatus.WARNING, "Estado geral: Atenção necessária", "warning"),
        (DiagnosticStatus.ERROR, "Estado geral: Erro encontrado", "error"),
    ),
)
def test_diagnostics_status_is_visually_distinct(
    qtbot: QtBot,
    status: DiagnosticStatus,
    label: str,
    semantic: str,
) -> None:
    page = DiagnosticsPage(lambda: _report(status), lambda: None)
    qtbot.addWidget(page)

    page._show_report(_report(status))

    assert page.status_label.text() == label
    assert page.status_label.property("semantic") == semantic


def test_diagnostics_shutdown_is_non_blocking_and_emits_completion(qtbot: QtBot) -> None:
    release = threading.Event()

    def operation() -> DiagnosticReport:
        release.wait(2)
        return _report()

    page = DiagnosticsPage(operation, release.set)
    qtbot.addWidget(page)
    page.start()
    qtbot.waitUntil(lambda: page.running)
    completed: list[bool] = []
    page.shutdown_completed.connect(lambda: completed.append(True))

    started = time.monotonic()
    assert not page.shutdown()
    assert time.monotonic() - started < 0.2
    qtbot.waitUntil(lambda: completed == [True], timeout=2_000)


def test_settings_shutdown_is_non_blocking_and_emits_completion(
    qtbot: QtBot, tmp_path: Path
) -> None:
    entered = threading.Event()
    release = threading.Event()

    def apply_concurrency(_value: int) -> None:
        entered.set()
        release.wait(2)

    service = SettingsService(
        JsonConfigurationStore(),
        tmp_path / "config.json",
        tmp_path / "default",
        apply_concurrency,
    )
    page = SettingsPage(service)
    qtbot.addWidget(page)
    page.save()
    assert entered.wait(1)
    completed: list[bool] = []
    page.shutdown_completed.connect(lambda: completed.append(True))

    started = time.monotonic()
    assert not page.shutdown()
    assert time.monotonic() - started < 0.2
    release.set()
    qtbot.waitUntil(lambda: completed == [True], timeout=2_000)

from __future__ import annotations

import threading
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QLabel, QPushButton, QScrollArea
from pytestqt.qtbot import QtBot

from noxflow.adapters.filesystem.paths import FixedPathProvider
from noxflow.bootstrap.container import build_foundation
from noxflow.domain.diagnostics import DatabaseDiagnostic, DiagnosticReport
from noxflow.domain.enums import DiagnosticStatus
from noxflow.domain.video import VideoMetadata
from noxflow.presentation.diagnostics_page import DiagnosticsPage
from noxflow.presentation.history_page import HistoryPageWidget
from noxflow.presentation.main_window import MainWindow
from noxflow.presentation.settings_page import SettingsPage

VIDEO_URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def _report() -> DiagnosticReport:
    return DiagnosticReport(
        status=DiagnosticStatus.APPROVED,
        app_version="0.7.0",
        python_version="3.12",
        python_architecture="64bit",
        operating_system="test",
        tools=(),
        database=DatabaseDiagnostic(True, "0005_queue_technical_detail", 5),
        paths=(),
    )


def _window(qtbot: QtBot) -> MainWindow:
    window = MainWindow(
        _report,
        lambda: None,
        video_analysis_operation=lambda _url: VideoMetadata("dQw4w9WgXcQ", "Vídeo"),
    )
    qtbot.addWidget(window)
    window.show()
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow)
    return window


def test_shell_exposes_four_real_navigation_destinations(qtbot: QtBot) -> None:
    window = _window(qtbot)
    assert tuple(window._page_indexes) == (
        "Início",
        "Produção",
        "Histórico",
        "Configurações",
    )
    for name, button in window.nav_buttons.items():
        assert button.accessibleName() == f"Abrir {name}"
        button.click()
        assert window.pages.currentIndex() == window._page_indexes[name]


def test_home_is_keyboard_first_and_routes_video_to_results(qtbot: QtBot) -> None:
    window = _window(qtbot)
    qtbot.waitUntil(window.home_page.url_input.hasFocus)
    window.home_page.url_input.setText(VIDEO_URL)
    QTest.keyClick(window.home_page.url_input, Qt.Key.Key_Return)
    assert window.pages.currentIndex() == window._page_indexes["Produção"]
    assert window.production_page.current_section() == "processo"
    qtbot.waitUntil(lambda: window.video_analysis.result.toPlainText() != "")
    assert "Título: Vídeo" in window.video_analysis.result.toPlainText()

    window.show_page("Configurações")
    QTest.keySequence(window, QKeySequence("Ctrl+L"))
    assert window.pages.currentIndex() == window._page_indexes["Início"]
    assert window.home_page.url_input.hasFocus()


def test_essential_navigation_fits_at_1024_by_640(qtbot: QtBot) -> None:
    window = _window(qtbot)
    window.resize(QSize(1024, 640))
    qtbot.wait(10)
    assert window.size().width() <= 1024
    assert window.size().height() <= 640
    for button in window.nav_buttons.values():
        assert button.isVisible()
        assert window.rect().contains(button.mapTo(window, button.rect().center()))
    analyze = window.findChild(QPushButton, "homeAnalyze")
    status = window.findChild(QLabel, "homeStatus")
    assert analyze is not None and analyze.isVisible()
    assert status is not None and status.isVisible()


def test_all_product_pages_remain_reachable_at_175_percent_equivalent(qtbot: QtBot) -> None:
    window = _window(qtbot)
    # 1024x640 physical pixels provide about 585x366 logical pixels at 175%.
    window.resize(QSize(585, 366))
    qtbot.wait(10)
    assert window.size() == QSize(585, 366)
    for name in window._page_indexes:
        window.show_page(name)
        current = window.pages.currentWidget()
        if name == "Produção":
            # The rail sits outside the scroll area (see main_window.py), so
            # the page itself is a plain shell wrapping both.
            scroll = current.findChild(QScrollArea)
            assert scroll is not None
            assert scroll.widgetResizable()
        elif name != "Início":
            assert isinstance(current, QScrollArea)
            assert current.widgetResizable()
        assert window.nav_buttons[name].isChecked()


def test_focus_indicator_and_accessible_url_name_are_defined(qtbot: QtBot) -> None:
    window = _window(qtbot)
    assert window.home_page.url_input.accessibleName() == "URL do YouTube"
    assert window.home_page.analyze_button.accessibleName() == "Analisar URL"
    window.home_page.url_input.setFocus()
    qtbot.waitUntil(window.home_page.url_input.hasFocus)


def test_home_status_exposes_semantic_flow_state(qtbot: QtBot) -> None:
    window = _window(qtbot)
    window.home_page.url_input.setText("https://example.invalid/video")
    window.home_page.start_analysis()

    assert window.home_page.status_label.property("semantic") == "error"
    assert "reconhecida" in window.home_page.status_label.text()


def test_results_tab_only_shows_the_tab_relevant_to_the_analyzed_source(
    qtbot: QtBot, tmp_path: Path
) -> None:
    from noxflow.domain.source import SourceKind

    foundation = build_foundation(FixedPathProvider(tmp_path / "produto"))
    window = MainWindow(
        _report,
        lambda: None,
        video_analysis_operation=lambda _url: VideoMetadata("dQw4w9WgXcQ", "Vídeo"),
        source_analysis=foundation.source_analysis,
        selection_model=foundation.selection,
    )
    qtbot.addWidget(window)
    try:
        assert window.source_analysis is not None
        video_tab = window._video_tab_index
        source_tab = window._source_tab_index
        assert source_tab is not None

        window._route_analysis(SourceKind.VIDEO)
        assert window.results_tabs.isTabVisible(video_tab)
        assert not window.results_tabs.isTabVisible(source_tab)
        assert window.results_tabs.currentWidget() is window.video_analysis

        window._route_analysis(SourceKind.PLAYLIST)
        assert not window.results_tabs.isTabVisible(video_tab)
        assert window.results_tabs.isTabVisible(source_tab)
        assert window.results_tabs.currentWidget() is window.source_analysis
    finally:
        window.close()
        foundation.close()


def test_real_foundation_wires_history_settings_and_diagnostics(
    qtbot: QtBot, tmp_path: Path
) -> None:
    foundation = build_foundation(FixedPathProvider(tmp_path / "produto"))
    window = MainWindow(
        foundation.diagnostics.execute,
        foundation.diagnostics.cancel,
        foundation.diagnostics.prepare,
        source_analysis=foundation.source_analysis,
        selection_model=foundation.selection,
        queue=foundation.queue,
        history=foundation.history,
        settings=foundation.settings,
    )
    qtbot.addWidget(window)
    try:
        assert isinstance(window.history_page, HistoryPageWidget)
        assert isinstance(window.settings_page, SettingsPage)
        assert isinstance(window.diagnostics_page, DiagnosticsPage)
        assert window.settings_page.current_config.queue_concurrency == 2
    finally:
        window.close()
        foundation.close()


def test_diagnostic_page_and_legacy_window_cannot_run_concurrently(qtbot: QtBot) -> None:
    release = threading.Event()

    def operation() -> DiagnosticReport:
        release.wait(2)
        return _report()

    window = MainWindow(operation, release.set)
    qtbot.addWidget(window)
    window.show()
    window.diagnostics_page.start()
    qtbot.waitUntil(lambda: window.diagnostics_page.running)
    window.open_diagnostic()
    assert window._dialog is None
    assert window.pages.currentIndex() == window._page_indexes["Configurações"]
    assert window.settings_tabs.currentWidget() is window._diagnostic_content
    release.set()
    qtbot.waitUntil(lambda: not window.diagnostics_page.running)

    window.open_diagnostic()
    assert window._dialog is not None
    assert not window.diagnostics_page.run_button.isEnabled()
    window._dialog.close()
    qtbot.waitUntil(window.diagnostics_page.run_button.isEnabled)

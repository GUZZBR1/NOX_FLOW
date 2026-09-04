"""Behavioral keyboard and accessibility checks for the complete M7 shell."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QPushButton, QWidget
from pytestqt.qtbot import QtBot

from noxflow.adapters.filesystem.config_store import JsonConfigurationStore
from noxflow.application.format_planner import FormatPlanner
from noxflow.application.queue_view import (
    ActionCompleted,
    OperationFailed,
    PageCompleted,
    QueueCountersSnapshot,
    QueuePageSnapshot,
    QueueRowSnapshot,
    RecoveryCompleted,
    RecoverySnapshot,
)
from noxflow.application.settings import SettingsService
from noxflow.domain.diagnostics import DatabaseDiagnostic, DiagnosticReport
from noxflow.domain.enums import DiagnosticStatus
from noxflow.domain.media import MediaFormat, MP3Bitrate
from noxflow.domain.queue import ArtifactKind, ArtifactTaskState, RecoveryAction
from noxflow.domain.source import SourceKind
from noxflow.domain.source_url import resolve
from noxflow.domain.transcript import SubtitleTrack, TrackType, TranscriptFormat
from noxflow.domain.video import VideoMetadata
from noxflow.ports.history import (
    ActionCompleted as HistoryActionCompleted,
)
from noxflow.ports.history import (
    HistoryFilter,
    HistoryPageSnapshot,
    HistoryRowSnapshot,
)
from noxflow.ports.history import (
    OperationFailed as HistoryOperationFailed,
)
from noxflow.ports.history import (
    PageCompleted as HistoryPageCompleted,
)
from noxflow.presentation import media_panel as media_panel_module
from noxflow.presentation import transcript_panel as transcript_panel_module
from noxflow.presentation.diagnostics_page import DiagnosticsPage
from noxflow.presentation.history_page import HistoryPageWidget
from noxflow.presentation.home_page import HomePage
from noxflow.presentation.main_window import MainWindow
from noxflow.presentation.media_panel import MediaPanel, MediaPanelState
from noxflow.presentation.queue_panel import QueuePanel
from noxflow.presentation.settings_page import SettingsPage
from noxflow.presentation.theme import apply_product_theme
from noxflow.presentation.transcript_panel import TranscriptPanel, TranscriptPanelState

# Every enqueue action now opens a blocking review confirmation first (see
# ``noxflow.presentation.review_dialog``); auto-accept it so keyboard-only
# submission tests keep exercising submission, not the confirmation dialog.


@pytest.fixture(autouse=True)
def _auto_confirm_review(monkeypatch: Any) -> None:
    monkeypatch.setattr(media_panel_module, "confirm_review", lambda *args, **kwargs: True)
    monkeypatch.setattr(transcript_panel_module, "confirm_review", lambda *args, **kwargs: True)


VIDEO_URL = "https://www.youtube.com/watch?v=abcdefghijk"
PLAYLIST_URL = "https://www.youtube.com/playlist?list=PL1234567890123456"
FORMATS = (
    MediaFormat(
        "137",
        "mp4",
        height=1080,
        fps=30,
        video_codec="h264",
        filesize=10 * 1024 * 1024,
    ),
    MediaFormat("140", "m4a", audio_codec="aac", filesize=1024 * 1024),
)


class _QueueFacade:
    def __init__(self) -> None:
        self.row = QueueRowSnapshot(
            job_id="job-1",
            task_id="task-1",
            item="Video acessivel",
            artifact=ArtifactKind.VIDEO,
            state=ArtifactTaskState.RUNNING,
            attempt=1,
        )
        self.actions: list[tuple[str, str | None]] = []

    def request_page(
        self,
        *,
        offset: int,
        limit: int,
        generation: int,
        completed: PageCompleted,
        failed: OperationFailed,
    ) -> None:
        del failed, limit
        rows = (self.row,) if offset == 0 else ()
        completed(
            QueuePageSnapshot(
                generation,
                offset,
                1,
                rows,
                QueueCountersSnapshot(running=1),
                paused=False,
            )
        )

    def request_recovery(
        self,
        *,
        generation: int,
        completed: RecoveryCompleted,
        failed: OperationFailed,
    ) -> None:
        del failed
        completed(RecoverySnapshot(generation, ()))

    def _done(
        self,
        action: str,
        target: str | None,
        generation: int,
        completed: ActionCompleted,
    ) -> None:
        self.actions.append((action, target))
        completed(generation, "Ação concluída pelo teclado.")

    def pause_queue(self, **kwargs: Any) -> None:
        self._done("pause", None, kwargs["generation"], kwargs["completed"])

    def resume_queue(self, **kwargs: Any) -> None:
        self._done("resume", None, kwargs["generation"], kwargs["completed"])

    def cancel_job(self, job_id: str, **kwargs: Any) -> None:
        self._done("cancel_job", job_id, kwargs["generation"], kwargs["completed"])

    def cancel_task(self, task_id: str, **kwargs: Any) -> None:
        self._done("cancel_task", task_id, kwargs["generation"], kwargs["completed"])

    def cancel_all(self, **kwargs: Any) -> None:
        self._done("cancel_all", None, kwargs["generation"], kwargs["completed"])

    def manual_retry(self, task_id: str, **kwargs: Any) -> None:
        self._done("retry", task_id, kwargs["generation"], kwargs["completed"])

    def resolve_recovery(self, task_id: str, action: RecoveryAction, **kwargs: Any) -> None:
        del action
        self._done("recovery", task_id, kwargs["generation"], kwargs["completed"])


class _HistoryFacade:
    def __init__(self) -> None:
        self.requests: list[HistoryFilter] = []
        self.actions: list[tuple[str, str]] = []

    def request_page(
        self,
        filters: HistoryFilter,
        *,
        offset: int,
        limit: int,
        generation: int,
        completed: HistoryPageCompleted,
        failed: HistoryOperationFailed,
    ) -> None:
        del failed, limit
        self.requests.append(filters)
        row = HistoryRowSnapshot(
            "operation-1",
            "Video historico",
            "origem",
            "video",
            "arquivo.mp4",
            datetime(2026, 8, 13, tzinfo=UTC),
            "Canal/arquivo.mp4",
            "completed",
            True,
        )
        completed(HistoryPageSnapshot(generation, offset, 1, (row,) if offset == 0 else ()))

    def open_file(
        self,
        operation_id: str,
        *,
        generation: int,
        completed: HistoryActionCompleted,
        failed: HistoryOperationFailed,
    ) -> None:
        del failed
        self.actions.append(("file", operation_id))
        completed(generation, "Arquivo solicitado.")

    def open_folder(
        self,
        operation_id: str,
        *,
        generation: int,
        completed: HistoryActionCompleted,
        failed: HistoryOperationFailed,
    ) -> None:
        del failed
        self.actions.append(("folder", operation_id))
        completed(generation, "Pasta solicitada.")


def _report() -> DiagnosticReport:
    return DiagnosticReport(
        status=DiagnosticStatus.APPROVED,
        app_version="0.6.0",
        python_version="3.12",
        python_architecture="64bit",
        operating_system="test",
        tools=(),
        database=DatabaseDiagnostic(True, "0005_queue_technical_detail", 5),
        paths=(),
    )


def _window(qtbot: QtBot) -> MainWindow:
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    apply_product_theme(app)
    window = MainWindow(_report, lambda: None)
    qtbot.addWidget(window)
    window.show()
    window.activateWindow()
    qtbot.waitUntil(window.isActiveWindow)
    return window


def _show(qtbot: QtBot, widget: QWidget) -> None:
    qtbot.addWidget(widget)
    widget.show()
    widget.activateWindow()
    qtbot.waitUntil(widget.isActiveWindow)


def test_sidebar_destinations_are_reachable_and_activated_without_mouse(qtbot: QtBot) -> None:
    window = _window(qtbot)
    for name, button in window.nav_buttons.items():
        button.setFocus()
        qtbot.waitUntil(button.hasFocus)
        QTest.keyClick(button, Qt.Key.Key_Space)
        assert window.pages.currentIndex() == window._page_indexes[name]
        assert button.isChecked()


def test_tab_and_shift_tab_cross_home_controls_without_focus_trap(qtbot: QtBot) -> None:
    window = _window(qtbot)
    window.show_page("Início")
    window.home_page.url_input.setFocus()
    qtbot.waitUntil(window.home_page.url_input.hasFocus)

    QTest.keyClick(window.home_page.url_input, Qt.Key.Key_Tab)
    assert window.home_page.analyze_button.hasFocus()
    QTest.keyClick(
        window.home_page.analyze_button,
        Qt.Key.Key_Tab,
        Qt.KeyboardModifier.ShiftModifier,
    )
    assert window.home_page.url_input.hasFocus()


def test_enter_runs_home_analysis_and_escape_closes_dialog(qtbot: QtBot) -> None:
    window = _window(qtbot)
    window.home_page.url_input.setText("inválida")
    QTest.keyClick(window.home_page.url_input, Qt.Key.Key_Return)
    assert "não é reconhecida" in window.home_page.status_label.text()
    assert window.home_page.url_input.hasFocus()

    window.open_diagnostic()
    dialog = window._dialog
    assert dialog is not None and dialog.isVisible()
    QTest.keyClick(dialog, Qt.Key.Key_Escape)
    qtbot.waitUntil(lambda: not dialog.isVisible())


def test_enabled_primary_controls_have_accessible_names(qtbot: QtBot) -> None:
    window = _window(qtbot)
    controls = (
        window.home_page.url_input,
        window.home_page.analyze_button,
        *window.nav_buttons.values(),
    )
    assert all(control.accessibleName().strip() for control in controls)
    assert all(control.focusPolicy() is not Qt.FocusPolicy.NoFocus for control in controls)

    window.home_page.analyze_button.setFocus()
    qtbot.waitUntil(window.home_page.analyze_button.hasFocus)
    app = QApplication.instance()
    assert isinstance(app, QApplication)
    assert "QPushButton:focus" in app.styleSheet()
    assert isinstance(window.focusWidget(), QPushButton)


@pytest.mark.parametrize(
    ("url", "expected_kind"),
    ((VIDEO_URL, SourceKind.VIDEO), (PLAYLIST_URL, SourceKind.PLAYLIST)),
)
def test_home_enter_dispatches_video_and_origin_urls_without_mouse(
    qtbot: QtBot,
    url: str,
    expected_kind: SourceKind,
) -> None:
    dispatched: list[tuple[str, SourceKind]] = []

    def dispatch(value: str) -> bool:
        dispatched.append((value, resolve(value).kind))
        return True

    page = HomePage(dispatch)
    _show(qtbot, page)
    page.url_input.setFocus()
    QTest.keyClicks(page.url_input, url)

    QTest.keyClick(page.url_input, Qt.Key.Key_Return)

    assert dispatched == [(url, expected_kind)]


def test_ctrl_l_returns_from_any_page_and_selects_the_complete_home_url(qtbot: QtBot) -> None:
    window = _window(qtbot)
    window.home_page.url_input.setText(VIDEO_URL)
    window.show_page("Histórico")

    QTest.keySequence(window, QKeySequence("Ctrl+L"))

    assert window.pages.currentIndex() == window._page_indexes["Início"]
    assert window.home_page.url_input.hasFocus()
    assert window.home_page.url_input.selectedText() == VIDEO_URL


def test_results_tabs_are_selected_and_changed_with_keyboard_only(qtbot: QtBot) -> None:
    window = MainWindow(
        _report,
        lambda: None,
        media_discover_formats=lambda _video_id: FORMATS,
        media_plan_video=FormatPlanner().plan,
    )
    _show(qtbot, window)

    QTest.keySequence(window, QKeySequence("Ctrl+2"))
    assert window.pages.currentIndex() == window._page_indexes["Produção"]
    assert window.production_page.current_section() == "processo"
    # No playlist/channel panel was wired here, so only "Vídeo individual"
    # exists; the unified output chooser lives inside it rather than in a
    # separate "Vídeo e MP3" tab, so keyboard reachability is checked there.
    assert window.results_tabs.count() == 1
    selector = window.video_analysis.output_selector
    assert selector is not None
    selector.video_checkbox.setFocus()
    qtbot.waitUntil(selector.video_checkbox.hasFocus)

    QTest.keyClick(selector.video_checkbox, Qt.Key.Key_Space)

    assert selector.video_checkbox.isChecked()


def test_media_output_and_quality_controls_are_configurable_by_keyboard(qtbot: QtBot) -> None:
    panel = MediaPanel(
        discover_formats=lambda _video_id: FORMATS,
        plan_video=FormatPlanner().plan,
    )
    panel.set_video(VideoMetadata("abcdefghijk", "Vídeo", duration_seconds=30))
    _show(qtbot, panel)
    panel.discover_button.setFocus()

    QTest.keyClick(panel.discover_button, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: panel.state is MediaPanelState.READY)
    qtbot.waitUntil(lambda: panel._thread is None)
    initial_bitrate = panel.bitrate_combo.currentData()
    panel.video_checkbox.setFocus()
    QTest.keyClick(panel.video_checkbox, Qt.Key.Key_Space)
    panel.mp3_checkbox.setFocus()
    QTest.keyClick(panel.mp3_checkbox, Qt.Key.Key_Space)
    panel.bitrate_combo.setFocus()
    QTest.keyClick(panel.bitrate_combo, Qt.Key.Key_Down)
    panel.cover_checkbox.setFocus()
    QTest.keyClick(panel.cover_checkbox, Qt.Key.Key_Space)

    assert not panel.video_checkbox.isChecked()
    assert panel.mp3_checkbox.isChecked()
    assert panel.bitrate_combo.currentData() is not initial_bitrate
    assert panel.bitrate_combo.currentData() is MP3Bitrate.KBPS_256
    assert not panel.cover_checkbox.isChecked()


def test_transcript_track_format_and_enabled_enqueue_work_by_keyboard(qtbot: QtBot) -> None:
    track = SubtitleTrack(
        "abcdefghijk",
        "pt-BR",
        "Português (Brasil)",
        TrackType.MANUAL,
        "vtt",
        VIDEO_URL,
    )
    enqueued: list[tuple[str, str, SubtitleTrack, TranscriptFormat]] = []
    panel = TranscriptPanel(
        discover=lambda _video_id, _title: (track,),
        enqueue_transcript=lambda video_id, title, selected, output: enqueued.append(
            (video_id, title, selected, output)
        ),
    )
    panel.set_video_context("abcdefghijk", "Vídeo")
    _show(qtbot, panel)
    panel.discover_button.setFocus()

    QTest.keyClick(panel.discover_button, Qt.Key.Key_Space)
    qtbot.waitUntil(lambda: panel.state is TranscriptPanelState.READY)
    qtbot.waitUntil(lambda: panel._thread is None)
    panel.format_combo.setFocus()
    QTest.keyClick(panel.format_combo, Qt.Key.Key_Down)
    panel.enqueue_button.setFocus()
    QTest.keyClick(panel.enqueue_button, Qt.Key.Key_Space)

    qtbot.waitUntil(lambda: len(enqueued) == 1)
    assert enqueued == [("abcdefghijk", "Vídeo", track, TranscriptFormat.MARKDOWN)]
    assert "persistido" in panel.status_label.text()


def test_download_search_selection_and_supported_action_work_by_keyboard(qtbot: QtBot) -> None:
    facade = _QueueFacade()
    panel = QueuePanel(facade, refresh_interval_ms=60_000)
    _show(qtbot, panel)
    qtbot.waitUntil(lambda: panel.model.rowCount() == 1)

    QTest.keySequence(panel, QKeySequence.StandardKey.Find)
    assert panel.search_edit.hasFocus()
    QTest.keyClicks(panel.search_edit, "acessivel")
    qtbot.waitUntil(lambda: panel.filter_model.rowCount() == 1)
    panel.queue_list.setFocus()
    QTest.keyClick(panel.queue_list, Qt.Key.Key_Home)
    QTest.keyClick(panel.queue_list, Qt.Key.Key_Space)
    panel.cancel_task_button.setFocus()
    QTest.keyClick(panel.cancel_task_button, Qt.Key.Key_Space)

    qtbot.waitUntil(lambda: facade.actions == [("cancel_task", "task-1")])
    assert panel.status_label.text() != "Aplicando ação…"
    panel.stop_refresh()


def test_history_filter_selection_and_open_action_work_by_keyboard(qtbot: QtBot) -> None:
    facade = _HistoryFacade()
    page = HistoryPageWidget(facade)
    _show(qtbot, page)
    page.search.setFocus()
    QTest.keyClicks(page.search, "historico")
    qtbot.wait(300)
    assert facade.requests[-1].search == "historico"
    page.table.setFocus()
    QTest.keyClick(page.table, Qt.Key.Key_Home)
    QTest.keyClick(page.table, Qt.Key.Key_Space)
    page.open_folder_button.setFocus()
    QTest.keyClick(page.open_folder_button, Qt.Key.Key_Space)

    assert facade.actions == [("folder", "operation-1")]
    assert page.status.text() == "Pasta solicitada."


def test_settings_can_be_edited_and_saved_without_mouse(qtbot: QtBot, tmp_path: Path) -> None:
    service = SettingsService(
        JsonConfigurationStore(),
        tmp_path / "config.json",
        tmp_path / "destino",
    )
    page = SettingsPage(service)
    _show(qtbot, page)
    page.concurrency.setFocus()
    QTest.keyClick(page.concurrency, Qt.Key.Key_Up)
    page.subtitle_language.setFocus()
    page.subtitle_language.selectAll()
    QTest.keyClicks(page.subtitle_language, "en")
    page.save_button.setFocus()
    QTest.keyClick(page.save_button, Qt.Key.Key_Space)

    qtbot.waitUntil(lambda: page._thread is None)
    saved = service.load()
    assert saved.queue_concurrency == 3
    assert saved.default_subtitle_language == "en"
    assert page.status_label.text().startswith("Configurações salvas.")


def test_diagnostics_actions_and_focus_progression_work_without_mouse(qtbot: QtBot) -> None:
    opened: list[bool] = []
    page = DiagnosticsPage(
        _report,
        lambda: None,
        recent_logs=lambda: "linha segura",
        open_logs=lambda: opened.append(True),
    )
    _show(qtbot, page)
    page.run_button.setFocus()
    QTest.keyClick(page.run_button, Qt.Key.Key_Space)
    qtbot.waitUntil(page.copy_button.isEnabled)
    page.logs_button.setFocus()
    QTest.keyClick(page.logs_button, Qt.Key.Key_Space)
    page.open_logs_button.setFocus()
    QTest.keyClick(page.open_logs_button, Qt.Key.Key_Space)
    focused_before_tab = page.focusWidget()
    QTest.keyClick(page.open_logs_button, Qt.Key.Key_Tab)

    assert "NoxFlow" in page.summary.toPlainText()
    assert page.logs.toPlainText() == "linha segura"
    assert opened == [True]
    assert page.focusWidget() is not focused_before_tab
    assert page.shutdown()

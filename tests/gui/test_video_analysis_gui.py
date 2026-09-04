from __future__ import annotations

import threading
import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget
from pytestqt.qtbot import QtBot

from noxflow.domain.diagnostics import DiagnosticReport
from noxflow.domain.video import (
    VideoAnalysisError,
    VideoAnalysisErrorCode,
    VideoAnalysisState,
    VideoMetadata,
)
from noxflow.presentation.main_window import MainWindow
from noxflow.presentation.video_analysis import VideoAnalysisPanel

URL = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def _click(qtbot: QtBot, widget: QWidget) -> None:
    qtbot.mouseClick(widget, Qt.MouseButton.LeftButton)  # type: ignore[no-untyped-call]


def test_empty_invalid_and_later_stage_urls(qtbot: QtBot) -> None:
    panel = VideoAnalysisPanel(lambda _: VideoMetadata("dQw4w9WgXcQ", "Example"))
    qtbot.addWidget(panel)
    for value in (
        "",
        "https://example.invalid/video",
        "https://youtube.com/playlist?list=PL123",
    ):
        panel.url_input.setText(value)
        _click(qtbot, panel.analyze_button)
        assert panel.state is VideoAnalysisState.FAILED


def test_success_runs_off_ui_and_double_click_is_idempotent(qtbot: QtBot) -> None:
    release = threading.Event()
    calls: list[str] = []
    threads: list[int] = []

    def operation(url: str) -> VideoMetadata:
        calls.append(url)
        threads.append(threading.get_ident())
        release.wait(1)
        return VideoMetadata("dQw4w9WgXcQ", "Example", channel="Canal", view_count=42)

    panel = VideoAnalysisPanel(operation)
    qtbot.addWidget(panel)
    panel.url_input.setText(URL)
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: len(calls) == 1)
    assert panel.cancel_button.isEnabled()
    panel.start_analysis()
    assert panel.state is VideoAnalysisState.ANALYZING
    panel.setWindowTitle("responsive")
    assert panel.windowTitle() == "responsive"
    release.set()
    qtbot.waitUntil(lambda: panel.state is VideoAnalysisState.COMPLETED)
    qtbot.waitUntil(lambda: panel._thread is None)
    assert threads[0] != threading.get_ident()
    assert "Título: Example" in panel.result.toPlainText()
    assert "Visualizações: 42" in panel.result.toPlainText()
    assert calls == [URL]


def test_cancel_is_idempotent_and_discards_late_completion(qtbot: QtBot) -> None:
    release = threading.Event()
    completed: list[object] = []
    cancels: list[int] = []

    def operation(_: str) -> VideoMetadata:
        release.wait(1)
        return VideoMetadata("dQw4w9WgXcQ", "cancelled")

    def cancel() -> None:
        cancels.append(1)
        release.set()

    panel = VideoAnalysisPanel(operation, cancel)
    panel.analysis_completed.connect(completed.append)
    qtbot.addWidget(panel)
    panel.url_input.setText(URL)
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel.state is VideoAnalysisState.ANALYZING)
    panel.cancel_analysis()
    panel.cancel_analysis()
    qtbot.waitUntil(lambda: panel.state is VideoAnalysisState.CANCELLED)
    assert cancels == [1]
    assert completed == []


def test_reanalysis_after_typed_error_and_clear(qtbot: QtBot) -> None:
    calls = 0

    def operation(_: str) -> VideoMetadata:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise VideoAnalysisError(
                VideoAnalysisErrorCode.NETWORK,
                "Não foi possível acessar o YouTube. Verifique a conexão.",
            )
        return VideoMetadata("dQw4w9WgXcQ", "ok")

    panel = VideoAnalysisPanel(operation)
    qtbot.addWidget(panel)
    panel.url_input.setText(URL)
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel.state is VideoAnalysisState.FAILED)
    assert "Verifique a conexão" in panel.status_label.text()
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel.state is VideoAnalysisState.COMPLETED)
    panel.clear()
    assert panel.state is VideoAnalysisState.IDLE
    assert panel.url_input.text() == ""
    assert panel.result.toPlainText() == ""


def test_metadata_section_starts_collapsed_and_still_receives_formatted_text(
    qtbot: QtBot,
) -> None:
    panel = VideoAnalysisPanel(
        lambda _: VideoMetadata("dQw4w9WgXcQ", "Example", channel="Canal", view_count=42)
    )
    qtbot.addWidget(panel)
    panel.show()
    assert not panel.metadata_section.is_expanded()
    assert not panel.result.isVisible()

    panel.url_input.setText(URL)
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel.state is VideoAnalysisState.COMPLETED)

    assert "Título: Example" in panel.result.toPlainText()
    assert "Visualizações: 42" in panel.result.toPlainText()
    assert not panel.metadata_section.is_expanded()

    panel.metadata_section.set_expanded(True)
    assert panel.result.isVisible()
    assert "Título: Example" in panel.result.toPlainText()


def test_warning_state(qtbot: QtBot) -> None:
    panel = VideoAnalysisPanel(
        lambda _: VideoMetadata("dQw4w9WgXcQ", "Example", warning="Disponibilidade limitada")
    )
    qtbot.addWidget(panel)
    panel.url_input.setText(URL)
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel.state is VideoAnalysisState.WARNING)
    assert "Aviso: Disponibilidade limitada" in panel.result.toPlainText()


def test_close_while_running_cancels_and_leaves_no_thread(qtbot: QtBot) -> None:
    release = threading.Event()

    def operation(_: str) -> VideoMetadata:
        release.wait(2)
        return VideoMetadata("dQw4w9WgXcQ", "closed")

    panel = VideoAnalysisPanel(operation, release.set)
    qtbot.addWidget(panel)
    panel.url_input.setText(URL)
    panel.show()
    _click(qtbot, panel.analyze_button)
    thread = panel._thread
    assert thread is not None and thread.isRunning()
    panel.close()
    assert release.is_set()
    qtbot.waitUntil(lambda: panel._thread is None)
    qtbot.waitUntil(lambda: not panel.isVisible())


def test_main_window_close_cancels_video_without_late_result(qtbot: QtBot) -> None:
    release = threading.Event()
    completed: list[object] = []

    def operation(_: str) -> VideoMetadata:
        release.wait(2)
        return VideoMetadata("dQw4w9WgXcQ", "late")

    def diagnostic_operation() -> DiagnosticReport:
        raise AssertionError("diagnóstico não deveria ser executado")

    window = MainWindow(
        diagnostic_operation,
        lambda: None,
        video_analysis_operation=operation,
        cancel_video_analysis=release.set,
    )
    qtbot.addWidget(window)
    panel = window.video_analysis
    panel.analysis_completed.connect(completed.append)
    panel.url_input.setText(URL)
    window.show()
    _click(qtbot, panel.analyze_button)
    thread = panel._thread
    assert thread is not None and thread.isRunning()
    window.close()
    assert release.is_set()
    qtbot.waitUntil(lambda: panel._thread is None)
    qtbot.waitUntil(lambda: not window.isVisible())
    assert completed == []


def test_close_remains_responsive_when_operation_has_not_cancelled_yet(qtbot: QtBot) -> None:
    release = threading.Event()

    def operation(_: str) -> VideoMetadata:
        release.wait(2)
        return VideoMetadata("dQw4w9WgXcQ", "closed later")

    panel = VideoAnalysisPanel(operation, lambda: None)
    qtbot.addWidget(panel)
    panel.url_input.setText(URL)
    panel.show()
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel.state is VideoAnalysisState.ANALYZING)
    started = time.monotonic()
    panel.close()
    elapsed = time.monotonic() - started
    assert elapsed < 0.2
    assert panel.isVisible()
    assert panel.state is VideoAnalysisState.CANCELLING
    release.set()
    qtbot.waitUntil(lambda: not panel.isVisible())
    assert panel._thread is None

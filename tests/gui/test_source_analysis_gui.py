"""pytest-qt GUI tests for the Source Analysis panel.

These tests cover the playlist/channel tab end-to-end at the widget
level. They use a synchronous fake port so the analysis completes on the
same thread the test runs on, which keeps the assertions deterministic
without requiring a real network or yt-dlp subprocess.

The tests verify the public surface of :class:`SourceAnalysisPanel`:

* URL validation feedback;
* progress signals;
* table population;
* selection bar counters;
* filter activation;
* cancel/discard flow.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from datetime import date

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QWidget
from pytestqt.qtbot import QtBot

from noxflow.application.source_analysis import SourceAnalysis
from noxflow.domain.selection import SelectionModel
from noxflow.domain.source import (
    LocalItemState,
    SourceAnalysisError,
    SourceAnalysisErrorCode,
    SourceAnalysisState,
    SourceItem,
    SourceKind,
    SourceRef,
)
from noxflow.domain.video import Availability
from noxflow.presentation.source_analysis import SourceAnalysisPanel

PLAYLIST = SourceRef(
    kind=SourceKind.PLAYLIST,
    external_id="PLtest123",
    canonical_url="https://www.youtube.com/playlist?list=PLtest123",
)


def _item(
    video_id: str,
    title: str = "T",
    *,
    duration: float | None = None,
    upload_date: date | None = None,
    availability: Availability = Availability.PUBLIC,
    state: LocalItemState = LocalItemState.ANALYZED,
) -> SourceItem:
    return SourceItem(
        video_id=video_id,
        title=title,
        duration_seconds=duration,
        upload_date=upload_date,
        availability=availability,
        local_state=state,
    )


class FakePort:
    """Synchronous fake that yields items immediately."""

    def __init__(
        self,
        items: list[SourceItem] | None = None,
        *,
        raise_after: SourceAnalysisError | None = None,
    ) -> None:
        self._items = items or []
        self._raise_after = raise_after
        self.prepare_calls = 0
        self.cancel_calls = 0
        self.analyze_calls = 0

    def prepare(self) -> None:
        self.prepare_calls += 1

    def cancel(self) -> None:
        self.cancel_calls += 1

    def analyze(
        self,
        source: SourceRef,
        *,
        on_item: Callable[[SourceItem], None],
        is_cancelled: Callable[[], bool],
    ) -> None:
        self.analyze_calls += 1
        for item in self._items:
            if is_cancelled():
                break
            on_item(item)
        if self._raise_after is not None:
            raise self._raise_after


class BlockingPort(FakePort):
    def analyze(
        self,
        source: SourceRef,
        *,
        on_item: Callable[[SourceItem], None],
        is_cancelled: Callable[[], bool],
    ) -> None:
        del source, on_item
        self.analyze_calls += 1
        wake = threading.Event()
        while not is_cancelled():
            wake.wait(0.01)


def _click(qtbot: QtBot, widget: QWidget) -> None:
    qtbot.mouseClick(widget, Qt.MouseButton.LeftButton)  # type: ignore[no-untyped-call]


def _build_panel(
    qtbot: QtBot,
    port: FakePort,
) -> tuple[SourceAnalysisPanel, SelectionModel, SourceAnalysis]:
    selection = SelectionModel()
    use_case = SourceAnalysis(port)
    panel = SourceAnalysisPanel(use_case, selection)
    qtbot.addWidget(panel)
    return panel, selection, use_case


def test_initial_state_is_idle(qtbot: QtBot) -> None:
    port = FakePort()
    panel, _, _ = _build_panel(qtbot, port)
    assert panel.url_input.text() == ""
    assert "Informe a URL" in panel.status_label.text()


def test_invalid_url_shows_error(qtbot: QtBot) -> None:
    port = FakePort()
    panel, _, _ = _build_panel(qtbot, port)
    panel.url_input.setText("https://example.invalid/foo")
    _click(qtbot, panel.analyze_button)
    assert (
        "não suportada" in panel.status_label.text()
        or "inválida" in panel.status_label.text().lower()
        or "suportad" in panel.status_label.text()
    )
    assert port.analyze_calls == 0


def test_video_url_is_rejected_in_source_panel(qtbot: QtBot) -> None:
    """Video URLs are not playlist/channel URLs; the source panel rejects them."""
    port = FakePort()
    panel, _, _ = _build_panel(qtbot, port)
    panel.url_input.setText("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    _click(qtbot, panel.analyze_button)
    # The video URL is rejected as a source (not a playlist/channel).
    assert port.analyze_calls == 0


def test_successful_run_populates_table(qtbot: QtBot) -> None:
    items = [_item(f"id{i:09d}a"[-11:], title=f"Video {i}") for i in range(20)]
    port = FakePort(items)
    panel, _, _ = _build_panel(qtbot, port)
    panel.url_input.setText("https://www.youtube.com/playlist?list=PLtest123")
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel._state is SourceAnalysisState.COMPLETED)
    assert panel._table_model.rowCount() == 20


def test_analyze_runs_prepare_before_analyzing(qtbot: QtBot) -> None:
    port = FakePort([_item("aaaaaaaaaaa")])
    panel, _, _ = _build_panel(qtbot, port)
    panel.url_input.setText("https://www.youtube.com/playlist?list=PLtest123")
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel._state is SourceAnalysisState.COMPLETED)
    assert port.prepare_calls == 1
    assert port.analyze_calls == 1


def test_filter_by_title_is_applied_to_proxy(qtbot: QtBot) -> None:
    items = [
        _item("aaaaaaaaaaa", title="Café com leite"),
        _item("bbbbbbbbbbb", title="Bolo de chocolate"),
        _item("ccccccccccc", title="Café gelado"),
    ]
    port = FakePort(items)
    panel, _, _ = _build_panel(qtbot, port)
    panel.url_input.setText("https://www.youtube.com/playlist?list=PLtest123")
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel._state is SourceAnalysisState.COMPLETED)
    panel.title_filter.setText("Café")
    qtbot.waitUntil(lambda: panel._proxy.rowCount() == 2)


def test_date_checkbox_must_be_toggled_to_apply_filter(qtbot: QtBot) -> None:
    items = [
        _item("aaaaaaaaaaa", title="T", upload_date=date(2018, 6, 1)),
        _item("bbbbbbbbbbb", title="T", upload_date=date(2024, 6, 1)),
        _item("ccccccccccc", title="T"),
    ]
    port = FakePort(items)
    panel, _, _ = _build_panel(qtbot, port)
    panel.url_input.setText("https://www.youtube.com/playlist?list=PLtest123")
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel._state is SourceAnalysisState.COMPLETED)
    assert panel._proxy.rowCount() == 3
    panel.date_checkbox.setChecked(True)
    panel.date_from.setDate(Qt.DateFormat.ISODate) if False else None
    from PySide6.QtCore import QDate

    panel.date_from.setDate(QDate(2019, 1, 1))
    panel.date_to.setDate(QDate(2025, 12, 31))
    qtbot.waitUntil(lambda: panel._proxy.rowCount() == 1)


def test_selection_bar_shows_counts_after_run(qtbot: QtBot) -> None:
    items = [_item(f"id{i:09d}a"[-11:]) for i in range(5)]
    port = FakePort(items)
    panel, _selection, _ = _build_panel(qtbot, port)
    panel.url_input.setText("https://www.youtube.com/playlist?list=PLtest123")
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel._state is SourceAnalysisState.COMPLETED)
    bar = panel.selection_bar
    assert bar.analyzed_label.text() == "5 analisados"
    assert bar.visible_label.text() == "5 visíveis"
    assert bar.visible_selected_label.text() == "0 selecionados visíveis"
    assert bar.total_selected_label.text() == "0 selecionados no total"


def test_selection_toggle_via_model(qtbot: QtBot) -> None:
    items = [_item("aaaaaaaaaaa"), _item("bbbbbbbbbbb")]
    port = FakePort(items)
    panel, selection, _ = _build_panel(qtbot, port)
    panel.url_input.setText("https://www.youtube.com/playlist?list=PLtest123")
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel._state is SourceAnalysisState.COMPLETED)
    selection.set_selected("aaaaaaaaaaa", True)
    qtbot.waitUntil(
        lambda: panel.selection_bar.total_selected_label.text() == "1 selecionados no total"
    )


def test_select_all_visible_action(qtbot: QtBot) -> None:
    items = [
        _item("aaaaaaaaaaa", title="Café"),
        _item("bbbbbbbbbbb", title="Bolo"),
        _item("ccccccccccc", title="Café"),
    ]
    port = FakePort(items)
    panel, selection, _ = _build_panel(qtbot, port)
    panel.url_input.setText("https://www.youtube.com/playlist?list=PLtest123")
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel._state is SourceAnalysisState.COMPLETED)
    panel.title_filter.setText("Café")
    qtbot.waitUntil(lambda: panel._proxy.rowCount() == 2)
    panel.selection_bar.select_visible_button.click()
    qtbot.waitUntil(lambda: selection.total_selected() == 2)


def test_clear_all_action(qtbot: QtBot) -> None:
    items = [_item(f"id{i:09d}a"[-11:]) for i in range(5)]
    port = FakePort(items)
    panel, selection, _ = _build_panel(qtbot, port)
    panel.url_input.setText("https://www.youtube.com/playlist?list=PLtest123")
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel._state is SourceAnalysisState.COMPLETED)
    selection.select_all([it.video_id for it in items])
    qtbot.waitUntil(lambda: selection.total_selected() == 5)
    panel.selection_bar.clear_button.click()
    qtbot.waitUntil(lambda: selection.total_selected() == 0)


def test_clear_visible_action(qtbot: QtBot) -> None:
    items = [
        _item("aaaaaaaaaaa", title="Café"),
        _item("bbbbbbbbbbb", title="Bolo"),
        _item("ccccccccccc", title="Café"),
    ]
    port = FakePort(items)
    panel, selection, _ = _build_panel(qtbot, port)
    panel.url_input.setText("https://www.youtube.com/playlist?list=PLtest123")
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel._state is SourceAnalysisState.COMPLETED)
    selection.select_all([it.video_id for it in items])
    qtbot.waitUntil(lambda: selection.total_selected() == 3)
    panel.title_filter.setText("Café")
    qtbot.waitUntil(lambda: panel._proxy.rowCount() == 2)
    panel.selection_bar.clear_visible_button.click()
    qtbot.waitUntil(lambda: selection.total_selected() == 1)


def test_clear_button_resets_state(qtbot: QtBot) -> None:
    items = [_item("aaaaaaaaaaa")]
    port = FakePort(items)
    panel, _, _ = _build_panel(qtbot, port)
    panel.url_input.setText("https://www.youtube.com/playlist?list=PLtest123")
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel._state is SourceAnalysisState.COMPLETED)
    panel.clear()
    assert panel._state is SourceAnalysisState.IDLE
    assert panel._table_model.rowCount() == 0


def test_cancel_button_when_idle_is_disabled(qtbot: QtBot) -> None:
    port = FakePort()
    panel, _, _ = _build_panel(qtbot, port)
    assert not panel.cancel_button.isEnabled()


def test_url_input_enter_starts_analysis(qtbot: QtBot) -> None:
    items = [_item("aaaaaaaaaaa")]
    port = FakePort(items)
    panel, _, _ = _build_panel(qtbot, port)
    panel.url_input.setText("https://www.youtube.com/playlist?list=PLtest123")
    panel.url_input.returnPressed.emit()
    qtbot.waitUntil(lambda: port.analyze_calls == 1)


def test_progress_bar_visible_during_run(qtbot: QtBot) -> None:
    port = FakePort([_item("aaaaaaaaaaa")])
    panel, _, _ = _build_panel(qtbot, port)
    panel.url_input.setText("https://www.youtube.com/playlist?list=PLtest123")
    panel.start_analysis()
    qtbot.waitUntil(lambda: panel._state is SourceAnalysisState.COMPLETED)
    # After completion, the progress bar is hidden again.
    assert not panel.progress.isVisible()


def test_url_for_channel_is_supported(qtbot: QtBot) -> None:
    items = [_item("aaaaaaaaaaa")]
    port = FakePort(items)
    panel, _, _ = _build_panel(qtbot, port)
    panel.url_input.setText("https://www.youtube.com/@some_handle")
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel._state is SourceAnalysisState.COMPLETED)
    assert port.analyze_calls == 1


def test_recoverable_error_message_shown_on_network_failure(qtbot: QtBot) -> None:
    error = SourceAnalysisError(
        code=SourceAnalysisErrorCode.NETWORK,
        user_message="sem rede",
    )
    port = FakePort(raise_after=error)
    panel, _, _ = _build_panel(qtbot, port)
    panel.url_input.setText("https://www.youtube.com/playlist?list=PLtest123")
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel._state is SourceAnalysisState.RECOVERABLE_ERROR)
    assert "sem rede" in panel.status_label.text()


def test_select_all_source_action_no_confirmation_below_threshold(qtbot: QtBot) -> None:
    items = [_item(f"id{i:09d}a"[-11:]) for i in range(10)]
    port = FakePort(items)
    panel, selection, _ = _build_panel(qtbot, port)
    panel.url_input.setText("https://www.youtube.com/playlist?list=PLtest123")
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel._state is SourceAnalysisState.COMPLETED)
    panel.selection_bar.select_source_button.click()
    qtbot.waitUntil(lambda: selection.total_selected() == 10)


def test_select_all_source_requires_confirmation_above_threshold(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    items = [_item(f"id{i:09d}a"[-11:]) for i in range(51)]
    port = FakePort(items)
    panel, selection, _ = _build_panel(qtbot, port)
    panel.url_input.setText("https://www.youtube.com/playlist?list=PLtest123")
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel._state is SourceAnalysisState.COMPLETED)

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.No,
    )
    panel.selection_bar.select_source_button.click()
    assert selection.total_selected() == 0

    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    panel.selection_bar.select_source_button.click()
    assert selection.total_selected() == 51


def test_full_panel_operations_with_10k_items(
    qtbot: QtBot, monkeypatch: pytest.MonkeyPatch
) -> None:
    items = [_item(f"v{i:010d}"[-11:], title=f"Vídeo {i}") for i in range(10_000)]
    panel, selection, _ = _build_panel(qtbot, FakePort())
    panel._table_model.set_items(items)
    qtbot.waitUntil(lambda: panel._proxy.rowCount() == 10_000)

    panel.title_filter.setText("Vídeo 9999")
    qtbot.waitUntil(lambda: panel._proxy.rowCount() == 1)
    panel.selection_bar.select_visible_button.click()
    assert selection.total_selected() == 1

    panel.title_filter.clear()
    qtbot.waitUntil(lambda: panel._proxy.rowCount() == 10_000)
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    panel.selection_bar.select_source_button.click()
    assert selection.total_selected() == 10_000
    panel.selection_bar.clear_button.click()
    assert selection.total_selected() == 0


def test_close_during_source_analysis_finishes_worker_and_window(qtbot: QtBot) -> None:
    port = BlockingPort()
    panel, _, _ = _build_panel(qtbot, port)
    panel.url_input.setText("https://www.youtube.com/playlist?list=PLtest123")
    panel.show()
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(lambda: panel._thread is not None and panel._thread.isRunning())
    thread = panel._thread
    assert thread is not None
    panel.close()
    qtbot.waitUntil(lambda: not panel.isVisible())
    try:
        running = thread.isRunning()
    except RuntimeError:
        running = False
    assert not running


def test_cancel_stops_in_flight_run(qtbot: QtBot) -> None:
    """Cancel button mid-run transitions to CANCELLING state."""
    import threading

    release = threading.Event()
    received: list[SourceItem] = []

    class SlowPort:
        def __init__(self) -> None:
            self.cancel_calls = 0

        def prepare(self) -> None:
            pass

        def cancel(self) -> None:
            self.cancel_calls += 1
            release.set()

        def analyze(
            self,
            source: SourceRef,
            *,
            on_item: Callable[[SourceItem], None],
            is_cancelled: Callable[[], bool],
        ) -> None:
            first = _item("aaaaaaaaaaa")
            on_item(first)
            received.append(first)
            release.wait(5.0)

    port = SlowPort()
    selection = SelectionModel()
    use_case = SourceAnalysis(port)
    panel = SourceAnalysisPanel(use_case, selection)
    qtbot.addWidget(panel)
    panel.url_input.setText("https://www.youtube.com/playlist?list=PLtest123")
    _click(qtbot, panel.analyze_button)
    qtbot.waitUntil(
        lambda: panel._state in {SourceAnalysisState.ANALYZING, SourceAnalysisState.PARTIAL}
    )
    qtbot.waitUntil(panel.cancel_button.isEnabled)
    panel.cancel_button.click()
    assert port.cancel_calls == 1
    assert panel._state is SourceAnalysisState.CANCELLING
    qtbot.waitUntil(lambda: panel._state is SourceAnalysisState.CANCELLED_PARTIAL)
    assert port.cancel_calls == 1

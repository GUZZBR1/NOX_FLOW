from __future__ import annotations

from datetime import UTC, datetime

import pytest
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from noxflow.ports.history import (
    ActionCompleted,
    HistoryFilter,
    HistoryPageSnapshot,
    HistoryRowSnapshot,
    OperationFailed,
    PageCompleted,
)
from noxflow.presentation.history_page import HistoryPageWidget


class FakeHistoryFacade:
    def __init__(self, total: int = 10_000) -> None:
        self.total = total
        self.requests: list[tuple[HistoryFilter, int, int, int]] = []
        self.actions: list[tuple[str, str]] = []

    def request_page(
        self,
        filters: HistoryFilter,
        *,
        offset: int,
        limit: int,
        generation: int,
        completed: PageCompleted,
        failed: OperationFailed,
    ) -> None:
        del failed
        self.requests.append((filters, offset, limit, generation))
        rows = tuple(
            HistoryRowSnapshot(
                f"task-{index}",
                f"Vídeo {index}",
                f"source-{index}",
                "video",
                "arquivo.mp4",
                datetime(2026, 8, 13, 12, tzinfo=UTC),
                "Canal/arquivo.mp4",
                "completed",
                True,
            )
            for index in range(offset, min(offset + limit, self.total))
        )
        completed(HistoryPageSnapshot(generation, offset, self.total, rows))

    def open_file(
        self,
        operation_id: str,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None:
        del failed
        self.actions.append(("file", operation_id))
        completed(generation, "Arquivo aberto.")

    def open_folder(
        self,
        operation_id: str,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None:
        del failed
        self.actions.append(("folder", operation_id))
        completed(generation, "Pasta aberta.")


@pytest.mark.parametrize("count", (1, 100, 1_000, 10_000))
def test_history_volume_matrix_stays_bounded(qtbot: QtBot, count: int) -> None:
    facade = FakeHistoryFacade(count)
    widget = HistoryPageWidget(facade)
    qtbot.addWidget(widget)
    assert widget.model.rowCount() == min(count, 100)
    assert facade.requests == [(HistoryFilter(), 0, 100, widget.model.generation)]


def test_history_widget_is_lazy_filters_and_uses_safe_facade_actions(qtbot: QtBot) -> None:
    facade = FakeHistoryFacade()
    widget = HistoryPageWidget(facade)
    qtbot.addWidget(widget)
    assert widget.model.rowCount() == 100
    assert facade.requests[0][1:3] == (0, 100)
    assert "10000 operações" in widget.status.text()

    widget.model.fetchMore()
    assert widget.model.rowCount() == 200
    assert facade.requests[-1][1:3] == (100, 100)

    widget.search.setText("canal")
    widget.type_filter.setCurrentIndex(1)
    qtbot.wait(300)
    assert facade.requests[-1][0].search == "canal"
    assert facade.requests[-1][0].artifact_type == "video"
    assert widget.model.rowCount() == 100

    widget.table.selectRow(0)
    qtbot.mouseClick(widget.open_file_button, Qt.MouseButton.LeftButton)  # type: ignore[no-untyped-call]
    qtbot.mouseClick(widget.open_folder_button, Qt.MouseButton.LeftButton)  # type: ignore[no-untyped-call]
    assert facade.actions == [("file", "task-0"), ("folder", "task-0")]


def test_history_refresh_consumes_pending_search_debounce(qtbot: QtBot) -> None:
    facade = FakeHistoryFacade()
    widget = HistoryPageWidget(facade)
    qtbot.addWidget(widget)
    initial_generation = widget.model.generation

    widget.search.setText("canal")
    widget.refresh()
    qtbot.wait(300)

    assert widget.model.generation == initial_generation + 1
    assert len(facade.requests) == 2
    assert facade.requests[-1] == (
        HistoryFilter(search="canal"),
        0,
        100,
        widget.model.generation,
    )

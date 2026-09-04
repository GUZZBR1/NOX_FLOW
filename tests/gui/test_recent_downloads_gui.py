from __future__ import annotations

from datetime import UTC, datetime

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QPushButton
from pytestqt.qtbot import QtBot

from noxflow.ports.history import (
    ActionCompleted,
    HistoryFilter,
    HistoryPageSnapshot,
    HistoryRowSnapshot,
    OperationFailed,
    PageCompleted,
)
from noxflow.presentation.recent_downloads import RecentDownloadsSection


class FakeHistoryFacade:
    def __init__(self, rows: tuple[HistoryRowSnapshot, ...] = ()) -> None:
        self.rows = rows
        self.requests: list[HistoryFilter] = []
        self.opened_folders: list[str] = []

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
        self.requests.append(filters)
        page = self.rows[offset : offset + limit]
        completed(HistoryPageSnapshot(generation, offset, len(self.rows), page))

    def open_file(
        self,
        operation_id: str,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None:
        del operation_id, generation, completed, failed

    def open_folder(
        self,
        operation_id: str,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None:
        del failed
        self.opened_folders.append(operation_id)
        completed(generation, "Pasta aberta.")


def _row(index: int, *, artifact_type: str = "video") -> HistoryRowSnapshot:
    return HistoryRowSnapshot(
        operation_id=f"task-{index}",
        title=f"Vídeo de demonstração {index}",
        source=f"source-{index}",
        artifact_type=artifact_type,
        result="arquivo.mp4",
        occurred_at=datetime(2026, 8, 13, 12, tzinfo=UTC),
        destination=f"Canal/arquivo-{index}.mp4",
        state="completed",
        destination_available=True,
    )


def test_empty_state_shown_without_completed_downloads(qtbot: QtBot) -> None:
    facade = FakeHistoryFacade(())
    widget = RecentDownloadsSection(facade)
    qtbot.addWidget(widget)

    assert widget.stack.currentWidget() is widget.empty_label
    assert facade.requests == [HistoryFilter(state="completed")]


def test_recent_downloads_shows_one_card_per_completed_item(qtbot: QtBot) -> None:
    facade = FakeHistoryFacade((_row(0, artifact_type="video"), _row(1, artifact_type="audio")))
    widget = RecentDownloadsSection(facade)
    qtbot.addWidget(widget)

    assert widget.stack.currentWidget() is widget.scroll_area
    cards_body = widget.scroll_area.widget()
    assert cards_body is not None
    cards = cards_body.findChildren(QLabel, "recentDownloadBadge")
    assert [card.text() for card in cards] == ["Vídeo", "Áudio"]


def test_card_click_emits_item_activated_with_operation_id(qtbot: QtBot) -> None:
    facade = FakeHistoryFacade((_row(0),))
    widget = RecentDownloadsSection(facade)
    qtbot.addWidget(widget)
    widget.show()

    cards_body = widget.scroll_area.widget()
    assert cards_body is not None
    card = cards_body.findChild(QFrame, "recentDownloadCard")
    assert card is not None
    with qtbot.waitSignal(widget.item_activated, timeout=1_000) as blocker:
        qtbot.mouseClick(card, Qt.MouseButton.LeftButton)  # type: ignore[no-untyped-call]
    assert blocker.args == ["task-0"]


def test_folder_button_opens_folder_without_activating_item(qtbot: QtBot) -> None:
    facade = FakeHistoryFacade((_row(0),))
    widget = RecentDownloadsSection(facade)
    qtbot.addWidget(widget)
    widget.show()

    activated: list[str] = []
    widget.item_activated.connect(activated.append)
    cards_body = widget.scroll_area.widget()
    assert cards_body is not None
    folder_button = cards_body.findChild(QPushButton, "recentDownloadOpenFolder")
    assert folder_button is not None
    qtbot.mouseClick(folder_button, Qt.MouseButton.LeftButton)  # type: ignore[no-untyped-call]

    assert facade.opened_folders == ["task-0"]
    assert activated == []

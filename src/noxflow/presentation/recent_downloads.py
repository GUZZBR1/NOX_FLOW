"""Recent-downloads strip shown below the URL card on the Início page."""

from __future__ import annotations

from contextlib import suppress
from datetime import datetime

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from noxflow.domain.queue import ArtifactTaskState
from noxflow.ports.history import (
    HistoryFilter,
    HistoryPageSnapshot,
    HistoryRowSnapshot,
    HistoryUiFacade,
)
from noxflow.presentation.history_page import HistoryTableModel
from noxflow.presentation.history_page import _type_label as type_label
from noxflow.presentation.theme import icon as themed_icon

_CARD_WIDTH = 180
_LIMIT = 6


def _type_icon(artifact_type: str) -> str:
    return {
        "video": "ri.movie-line",
        "audio": "ri.music-2-line",
        "transcript": "ri.file-text-line",
    }.get(artifact_type, "ri.file-line")


def _relative_time(occurred_at: datetime) -> str:
    now = datetime.now(occurred_at.tzinfo) if occurred_at.tzinfo is not None else datetime.now()
    seconds = (now - occurred_at).total_seconds()
    if seconds < 60:
        return "agora mesmo"
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"há {minutes} min"
    hours = int(minutes // 60)
    if hours < 24:
        return f"há {hours} h"
    days = int(hours // 24)
    if days < 30:
        return f"há {days} dia{'s' if days != 1 else ''}"
    return occurred_at.astimezone().strftime("%d/%m/%Y")


class _ClickableCard(QFrame):
    """A card-role QFrame that also reports a plain left-click."""

    clicked = Signal()

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)


class RecentDownloadsSection(QWidget):
    """Show the last few successful downloads; reuses the Histórico facade/model.

    No thumbnail is ever fetched or persisted for this: the app keeps no
    reusable image after a download finishes (a thumbnail is, at most,
    embedded transiently into an MP3 cover and then discarded), so each
    card falls back to a fixed icon for its artifact type.
    """

    item_activated = Signal(str)
    _folder_opened = Signal(int, str)
    _folder_failed = Signal(int, str)

    def __init__(
        self,
        facade: HistoryUiFacade,
        *,
        limit: int = _LIMIT,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("recentDownloads")
        self._facade = facade

        heading = QLabel("Downloads recentes")
        heading.setObjectName("recentDownloadsHeading")

        self.model = HistoryTableModel(facade.request_page, page_size=limit, parent=self)

        self.empty_label = QLabel("Seus downloads recentes vão aparecer aqui.")
        self.empty_label.setObjectName("recentDownloadsEmpty")
        self.empty_label.setProperty("role", "muted")
        self.empty_label.setWordWrap(True)

        cards_body = QWidget()
        self._cards_layout = QHBoxLayout(cards_body)
        self._cards_layout.setContentsMargins(0, 0, 0, 0)
        self._cards_layout.setSpacing(12)
        self._cards_layout.addStretch(1)

        self.scroll_area = QScrollArea()
        self.scroll_area.setObjectName("recentDownloadsScroll")
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll_area.setFixedHeight(158)
        self.scroll_area.setWidget(cards_body)

        self.stack = QStackedWidget()
        self.stack.addWidget(self.scroll_area)
        self.stack.addWidget(self.empty_label)

        self.status_label = QLabel()
        self.status_label.setObjectName("recentDownloadsStatus")
        self.status_label.setProperty("role", "muted")
        self.status_label.hide()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        layout.addWidget(heading)
        layout.addWidget(self.stack)
        layout.addWidget(self.status_label)

        self.model.page_applied.connect(self._rebuild_cards)
        self._folder_opened.connect(self._folder_open_completed)
        self._folder_failed.connect(self._folder_open_failed)
        self.refresh()

    def refresh(self) -> None:
        self.model.set_filters(HistoryFilter(state=ArtifactTaskState.COMPLETED.value))

    def _rebuild_cards(self, value: object) -> None:
        if not isinstance(value, HistoryPageSnapshot):
            return
        while self._cards_layout.count() > 1:
            item = self._cards_layout.takeAt(0)
            widget = item.widget() if item is not None else None
            if widget is not None:
                widget.deleteLater()
        rows = [self.model.row_snapshot(i) for i in range(self.model.rowCount())]
        for row in rows:
            if row is not None:
                position = self._cards_layout.count() - 1
                self._cards_layout.insertWidget(position, self._build_card(row))
        self.stack.setCurrentWidget(self.scroll_area if rows else self.empty_label)

    def _build_card(self, row: HistoryRowSnapshot) -> QWidget:
        card = _ClickableCard()
        card.setObjectName("recentDownloadCard")
        card.setAccessibleName(f"Abrir {row.title} no histórico")
        card.setProperty("role", "card")
        card.setFixedWidth(_CARD_WIDTH)
        card.setCursor(Qt.CursorShape.PointingHandCursor)

        icon_label = QLabel()
        icon_label.setPixmap(themed_icon(_type_icon(row.artifact_type)).pixmap(28, 28))
        icon_label.setAlignment(Qt.AlignmentFlag.AlignLeft)

        title_label = QLabel()
        title_label.setWordWrap(False)
        metrics = title_label.fontMetrics()
        available = _CARD_WIDTH - 24
        title_label.setText(metrics.elidedText(row.title, Qt.TextElideMode.ElideRight, available))
        title_label.setToolTip(row.title)

        badge = QLabel(type_label(row.artifact_type))
        badge.setObjectName("recentDownloadBadge")
        badge.setProperty("role", "sectionLabel")

        date_label = QLabel(_relative_time(row.occurred_at))
        date_label.setProperty("role", "muted")

        folder_button = QPushButton()
        folder_button.setObjectName("recentDownloadOpenFolder")
        folder_button.setAccessibleName(f"Abrir pasta de {row.title}")
        folder_button.setToolTip("Abrir pasta")
        folder_button.setProperty("railButton", True)
        folder_button.setIcon(themed_icon("ri.folder-open-line"))
        folder_button.setFixedSize(26, 26)
        folder_button.setEnabled(row.destination_available)
        folder_button.clicked.connect(lambda: self._open_folder(row.operation_id, row.title))

        bottom_row = QHBoxLayout()
        bottom_row.addWidget(date_label, 1)
        bottom_row.addWidget(folder_button)

        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(12, 12, 12, 10)
        card_layout.setSpacing(6)
        card_layout.addWidget(icon_label)
        card_layout.addWidget(title_label)
        card_layout.addWidget(badge)
        card_layout.addStretch(1)
        card_layout.addLayout(bottom_row)

        card.clicked.connect(lambda: self.item_activated.emit(row.operation_id))
        return card

    def _open_folder(self, operation_id: str, title: str) -> None:
        generation = self.model.generation

        def completed(callback_generation: int, message: str) -> None:
            with suppress(RuntimeError):
                self._folder_opened.emit(callback_generation, message)

        def failed(callback_generation: int, message: str) -> None:
            with suppress(RuntimeError):
                self._folder_failed.emit(callback_generation, message)

        try:
            self._facade.open_folder(
                operation_id,
                generation=generation,
                completed=completed,
                failed=failed,
            )
        except Exception as exc:
            self._show_status(str(exc) or f"Não foi possível abrir a pasta de {title}.")

    @Slot(int, str)
    def _folder_open_completed(self, generation: int, message: str) -> None:
        del message
        if generation == self.model.generation:
            self.status_label.hide()

    @Slot(int, str)
    def _folder_open_failed(self, generation: int, message: str) -> None:
        if generation == self.model.generation:
            self._show_status(message)

    def _show_status(self, message: str) -> None:
        self.status_label.setText(message)
        self.status_label.show()

"""Paginated Qt history page backed by the presentation-neutral M7 facade."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from datetime import date, datetime, time
from enum import IntEnum

from PySide6.QtCore import (
    QAbstractTableModel,
    QDate,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from noxflow.ports.history import (
    HistoryFilter,
    HistoryPageSnapshot,
    HistoryRowSnapshot,
    HistoryUiFacade,
)
from noxflow.presentation.theme import icon as themed_icon


class HistoryColumn(IntEnum):
    TITLE = 0
    SOURCE = 1
    TYPE = 2
    RESULT = 3
    DATE = 4
    DESTINATION = 5
    STATE = 6


class HistoryTableModel(QAbstractTableModel):
    """Fetch bounded pages and discard responses from stale filter generations."""

    load_failed = Signal(str)
    page_applied = Signal(object)
    _page_arrived = Signal(object)
    _page_rejected = Signal(int, int, str)

    def __init__(
        self,
        request_page: Callable[..., None],
        *,
        page_size: int = 100,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        if page_size < 1:
            raise ValueError("page size must be positive")
        self._request_page = request_page
        self._page_size = page_size
        self._filters = HistoryFilter()
        self._rows: list[HistoryRowSnapshot] = []
        self._total: int | None = None
        self._generation = 0
        self._pending_offsets: set[int] = set()
        self._page_arrived.connect(self._apply_page)
        self._page_rejected.connect(self._reject_page)

    @property
    def generation(self) -> int:
        return self._generation

    def row_snapshot(self, row: int) -> HistoryRowSnapshot | None:
        return self._rows[row] if 0 <= row < len(self._rows) else None

    def set_filters(self, filters: HistoryFilter) -> None:
        self._filters = filters
        self.refresh()

    def refresh(self) -> None:
        self._generation += 1
        self._pending_offsets.clear()
        self.beginResetModel()
        self._rows.clear()
        self._total = None
        self.endResetModel()
        self._load(0)

    def rowCount(
        self,
        parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
    ) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(
        self,
        parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
    ) -> int:
        return 0 if parent.isValid() else len(HistoryColumn)

    def canFetchMore(
        self,
        parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
    ) -> bool:
        if parent.isValid() or self._pending_offsets:
            return False
        return self._total is None or len(self._rows) < self._total

    def fetchMore(
        self,
        parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
    ) -> None:
        if not parent.isValid() and self.canFetchMore(parent):
            self._load(len(self._rows))

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if orientation is not Qt.Orientation.Horizontal or role != Qt.ItemDataRole.DisplayRole:
            return None
        headers = ("Título", "Origem", "Tipo", "Resultado", "Data", "Destino", "Estado")
        return headers[section] if 0 <= section < len(headers) else None

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        row = self.row_snapshot(index.row()) if index.isValid() else None
        if row is None:
            return None
        if role == Qt.ItemDataRole.UserRole:
            return row
        if role == Qt.ItemDataRole.ToolTipRole:
            return row.result or row.destination or None
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        values = (
            row.title,
            row.source,
            _type_label(row.artifact_type),
            row.result,
            row.occurred_at.astimezone().strftime("%d/%m/%Y %H:%M"),
            row.destination,
            _state_label(row.state),
        )
        return values[index.column()] if 0 <= index.column() < len(values) else None

    def _load(self, offset: int) -> None:
        generation = self._generation
        self._pending_offsets.add(offset)

        def completed(page: HistoryPageSnapshot) -> None:
            with suppress(RuntimeError):
                self._page_arrived.emit(page)

        def failed(callback_generation: int, message: str) -> None:
            with suppress(RuntimeError):
                self._page_rejected.emit(callback_generation, offset, message)

        try:
            self._request_page(
                self._filters,
                offset=offset,
                limit=self._page_size,
                generation=generation,
                completed=completed,
                failed=failed,
            )
        except Exception as error:
            self._pending_offsets.discard(offset)
            self.load_failed.emit(str(error) or "Não foi possível consultar o histórico.")

    @Slot(object)
    def _apply_page(self, value: object) -> None:
        if not isinstance(value, HistoryPageSnapshot) or value.generation != self._generation:
            return
        self._pending_offsets.discard(value.offset)
        if value.offset != len(self._rows):
            return
        self._total = value.total
        if value.rows:
            first = len(self._rows)
            self.beginInsertRows(QModelIndex(), first, first + len(value.rows) - 1)
            self._rows.extend(value.rows)
            self.endInsertRows()
        self.page_applied.emit(value)

    @Slot(int, int, str)
    def _reject_page(self, generation: int, offset: int, message: str) -> None:
        if generation != self._generation:
            return
        self._pending_offsets.discard(offset)
        self.load_failed.emit(message)


class HistoryPageWidget(QWidget):
    """Dense history browser; all external actions remain behind safe facade callbacks."""

    _action_done = Signal(int, str)
    _action_failed = Signal(int, str)

    def __init__(self, facade: HistoryUiFacade, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._facade = facade
        self.search = QLineEdit()
        self.search.setObjectName("historySearch")
        self.search.setAccessibleName("Buscar no histórico")
        self.search.setPlaceholderText("Buscar título, origem, resultado ou erro")
        self.type_filter = QComboBox()
        self.type_filter.setObjectName("historyTypeFilter")
        _fill_combo(
            self.type_filter,
            (
                ("Todos os tipos", None),
                ("Vídeo", "video"),
                ("Áudio", "audio"),
                ("Transcrição", "transcript"),
            ),
        )
        self.state_filter = QComboBox()
        self.state_filter.setObjectName("historyStateFilter")
        _fill_combo(
            self.state_filter,
            (
                ("Todos os estados", None),
                ("Concluído", "completed"),
                ("Duplicado", "skipped_duplicate"),
                ("Falhou", "failed"),
                ("Cancelado", "cancelled"),
                ("Em andamento", "running"),
                ("Pendente", "pending"),
            ),
        )
        self.from_enabled = QCheckBox("De")
        self.from_date = QDateEdit(QDate.currentDate().addMonths(-1))
        self.from_date.setCalendarPopup(True)
        self.from_date.setEnabled(False)
        self.until_enabled = QCheckBox("Até")
        self.until_date = QDateEdit(QDate.currentDate())
        self.until_date.setCalendarPopup(True)
        self.until_date.setEnabled(False)
        self.table = QTableView()
        self.table.setObjectName("historyTable")
        self.table.setAccessibleName("Operações do histórico")
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableView.SelectionMode.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.model = HistoryTableModel(facade.request_page, parent=self)
        self.table.setModel(self.model)
        self.table.horizontalHeader().setStretchLastSection(True)
        self.status = QLabel("Carregando histórico…")
        self.status.setObjectName("historyStatus")
        self.open_file_button = QPushButton("Abrir arquivo")
        self.open_file_button.setObjectName("historyOpenFile")
        self.open_file_button.setIcon(themed_icon("ri.file-3-line"))
        self.open_folder_button = QPushButton("Abrir pasta")
        self.open_folder_button.setObjectName("historyOpenFolder")
        self.open_folder_button.setIcon(themed_icon("ri.folder-open-line"))
        self.open_file_button.setEnabled(False)
        self.open_folder_button.setEnabled(False)

        filters = QGridLayout()
        filters.setHorizontalSpacing(8)
        filters.setVerticalSpacing(8)
        filters.addWidget(self.search, 0, 0, 1, 2)
        filters.addWidget(self.type_filter, 1, 0)
        filters.addWidget(self.state_filter, 1, 1)
        filters.addWidget(self.from_enabled, 2, 0)
        filters.addWidget(self.from_date, 2, 1)
        filters.addWidget(self.until_enabled, 3, 0)
        filters.addWidget(self.until_date, 3, 1)
        filters.setColumnStretch(0, 1)
        filters.setColumnStretch(1, 1)
        actions = QHBoxLayout()
        actions.addWidget(self.status, 1)
        actions.addWidget(self.open_file_button)
        actions.addWidget(self.open_folder_button)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(filters)
        layout.addWidget(self.table, 1)
        layout.addLayout(actions)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(250)
        self.search.textChanged.connect(self._search_timer.start)
        self._search_timer.timeout.connect(self.refresh)
        self.type_filter.currentIndexChanged.connect(self.refresh)
        self.state_filter.currentIndexChanged.connect(self.refresh)
        self.from_enabled.toggled.connect(self.from_date.setEnabled)
        self.from_enabled.toggled.connect(self.refresh)
        self.until_enabled.toggled.connect(self.until_date.setEnabled)
        self.until_enabled.toggled.connect(self.refresh)
        self.from_date.dateChanged.connect(self.refresh)
        self.until_date.dateChanged.connect(self.refresh)
        self.table.selectionModel().selectionChanged.connect(self._selection_changed)
        self.table.doubleClicked.connect(lambda _index: self._open(False))
        self.open_file_button.clicked.connect(lambda: self._open(False))
        self.open_folder_button.clicked.connect(lambda: self._open(True))
        self.model.page_applied.connect(self._page_applied)
        self.model.load_failed.connect(self.status.setText)
        self._action_done.connect(self._show_action_result)
        self._action_failed.connect(self._show_action_error)
        self.refresh()

    @Slot()
    def refresh(self) -> None:
        self._search_timer.stop()
        zone = datetime.now().astimezone().tzinfo
        start = (
            datetime.combine(_python_date(self.from_date.date()), time.min, tzinfo=zone)
            if self.from_enabled.isChecked()
            else None
        )
        until = (
            datetime.combine(_python_date(self.until_date.date()), time.max, tzinfo=zone)
            if self.until_enabled.isChecked()
            else None
        )
        if start is not None and until is not None and start > until:
            self.status.setText("O início do período deve ser anterior ao fim.")
            return
        self.status.setText("Carregando histórico…")
        self.model.set_filters(
            HistoryFilter(
                search=self.search.text(),
                artifact_type=self.type_filter.currentData(),
                state=self.state_filter.currentData(),
                started_from=start,
                started_until=until,
            )
        )
        self._selection_changed()

    @Slot(object)
    def _page_applied(self, value: object) -> None:
        if isinstance(value, HistoryPageSnapshot):
            self.status.setText(f"{value.total} operações — {self.model.rowCount()} exibidas")

    @Slot()
    def _selection_changed(self) -> None:
        selected = self.table.selectionModel().selectedRows()
        row = self.model.row_snapshot(selected[0].row()) if selected else None
        enabled = row is not None and row.destination_available
        self.open_file_button.setEnabled(enabled)
        self.open_folder_button.setEnabled(enabled)

    def _open(self, folder: bool) -> None:
        selected = self.table.selectionModel().selectedRows()
        row = self.model.row_snapshot(selected[0].row()) if selected else None
        if row is None or not row.destination_available:
            return
        generation = self.model.generation
        action = self._facade.open_folder if folder else self._facade.open_file
        action(
            row.operation_id,
            generation=generation,
            completed=lambda callback_generation, message: self._action_done.emit(
                callback_generation, message
            ),
            failed=lambda callback_generation, message: self._action_failed.emit(
                callback_generation, message
            ),
        )

    @Slot(int, str)
    def _show_action_result(self, generation: int, message: str) -> None:
        if generation == self.model.generation:
            self.status.setText(message)

    @Slot(int, str)
    def _show_action_error(self, generation: int, message: str) -> None:
        if generation == self.model.generation:
            self.status.setText(message)
            self.model.refresh()


def _fill_combo(combo: QComboBox, items: tuple[tuple[str, str | None], ...]) -> None:
    for label, value in items:
        combo.addItem(label, value)


def _python_date(value: QDate) -> date:
    return date(value.year(), value.month(), value.day())


def _type_label(value: str) -> str:
    return {"video": "Vídeo", "audio": "Áudio", "transcript": "Transcrição"}.get(value, value)


def _state_label(value: str) -> str:
    return {
        "pending": "Pendente",
        "ready": "Pronto",
        "running": "Em andamento",
        "retry_wait": "Aguardando nova tentativa",
        "paused": "Pausado",
        "completed": "Concluído",
        "skipped_duplicate": "Já existente",
        "failed": "Falhou",
        "cancelled": "Cancelado",
        "interrupted": "Interrompido",
    }.get(value, value)


HistoryPage = HistoryPageWidget

__all__ = ("HistoryColumn", "HistoryPage", "HistoryPageWidget", "HistoryTableModel")

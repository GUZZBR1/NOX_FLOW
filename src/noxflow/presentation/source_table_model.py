"""Qt model/view primitives for multi-item source analysis.

The :class:`SourceTableModel` is a slim ``QAbstractTableModel`` that owns
the immutable list of :class:`SourceItem` instances and exposes a
checkbox column for selection. The model queries the domain
:class:`SelectionModel` for the per-row selection state — it never
duplicates that state, which means a filter change cannot lose
selections.

:class:`SourceFilterProxyModel` is a ``QSortFilterProxyModel`` that
combines text, date-range, duration-range, availability and local-state
filters in a single ``filterAcceptsRow`` check.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from enum import Enum

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QSortFilterProxyModel,
    Qt,
    Signal,
)
from PySide6.QtGui import QColor, QStandardItem  # noqa: F401  (kept for tests)

from noxflow.domain.selection import SelectionModel
from noxflow.domain.source import LocalItemState, SourceItem
from noxflow.domain.video import Availability
from noxflow.presentation import theme


class SourceColumn(int, Enum):
    SELECTION = 0
    POSITION = 1
    TITLE = 2
    DATE = 3
    DURATION = 4
    AVAILABILITY = 5
    STATE = 6


@dataclass(frozen=True, slots=True)
class SourceFilterState:
    """Snapshot of the active filter set.

    Empty / ``None`` fields mean "no constraint". The proxy applies each
    rule independently. All rules are combined with AND.
    """

    text: str = ""
    date_from: date | None = None
    date_to: date | None = None
    duration_min_seconds: float | None = None
    duration_max_seconds: float | None = None
    availability: Availability | None = None
    state: LocalItemState | None = None

    def is_active(self) -> bool:
        return bool(
            self.text
            or self.date_from is not None
            or self.date_to is not None
            or self.duration_min_seconds is not None
            or self.duration_max_seconds is not None
            or self.availability is not None
            or self.state is not None
        )


class SourceTableModel(QAbstractTableModel):
    """Slim QAbstractTableModel that wraps the source items list.

    The model does not duplicate selection state: ``data()`` consults the
    provided :class:`SelectionModel` for the checkbox state. The model's
    own ``setData()`` implementation forwards toggles to the selection
    model, which then emits ``dataChanged`` for every row whose state
    changed.
    """

    selection_toggled = Signal(str, bool)  # video_id, new_state

    def __init__(self, selection: SelectionModel, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._items: list[SourceItem] = []
        self._row_by_id: dict[str, int] = {}
        self._selection = selection
        self._selection.add_listener(self._on_selection_changed)
        self._last_snapshot: frozenset[str] = self._selection.selected()

    # ------------------------------------------------------------------
    # Public API used by the application layer
    # ------------------------------------------------------------------

    def set_items(self, items: Iterable[SourceItem]) -> None:
        new_items = list(items)
        if len(new_items) == len(self._items) and all(
            a.video_id == b.video_id for a, b in zip(self._items, new_items, strict=True)
        ):
            return
        self.beginResetModel()
        self._items = new_items
        self._row_by_id = {item.video_id: row for row, item in enumerate(new_items)}
        self.endResetModel()

    def append_items(self, items: tuple[SourceItem, ...]) -> None:
        if not items:
            return
        first = len(self._items)
        last = first + len(items) - 1
        self.beginInsertRows(QModelIndex(), first, last)
        self._items.extend(items)
        self._row_by_id.update((item.video_id, row) for row, item in enumerate(items, start=first))
        self.endInsertRows()

    def items(self) -> tuple[SourceItem, ...]:
        return tuple(self._items)

    def item_at(self, row: int) -> SourceItem | None:
        if 0 <= row < len(self._items):
            return self._items[row]
        return None

    def clear(self) -> None:
        if not self._items:
            return
        self.beginResetModel()
        self._items = []
        self._row_by_id.clear()
        self.endResetModel()

    # ------------------------------------------------------------------
    # Qt model contract
    # ------------------------------------------------------------------

    def rowCount(
        self,
        parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
    ) -> int:
        if parent.isValid():
            return 0
        return len(self._items)

    def columnCount(
        self,
        parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
    ) -> int:
        if parent.isValid():
            return 0
        return len(SourceColumn)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if orientation is not Qt.Orientation.Horizontal:
            return None
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        if section == SourceColumn.SELECTION:
            return "☐"
        if section == SourceColumn.POSITION:
            return "#"
        if section == SourceColumn.TITLE:
            return "Título"
        if section == SourceColumn.DATE:
            return "Data"
        if section == SourceColumn.DURATION:
            return "Duração"
        if section == SourceColumn.AVAILABILITY:
            return "Disponibilidade"
        if section == SourceColumn.STATE:
            return "Estado"
        return None

    def flags(self, index: QModelIndex | QPersistentModelIndex) -> Qt.ItemFlag:
        if not index.isValid():
            return Qt.ItemFlag.NoItemFlags
        base = Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable
        if index.column() == SourceColumn.SELECTION:
            return base | Qt.ItemFlag.ItemIsUserCheckable
        return base

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if not index.isValid():
            return None
        row = index.row()
        if not 0 <= row < len(self._items):
            return None
        item = self._items[row]
        col = index.column()
        if col == SourceColumn.SELECTION:
            if role == Qt.ItemDataRole.CheckStateRole:
                return (
                    Qt.CheckState.Checked
                    if self._selection.is_selected(item.video_id)
                    else Qt.CheckState.Unchecked
                )
            if role == Qt.ItemDataRole.UserRole:
                return item.video_id
            return None
        if role == Qt.ItemDataRole.UserRole:
            return item.video_id
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            if col == SourceColumn.POSITION:
                return "" if item.position is None else str(item.position)
            if col == SourceColumn.TITLE:
                return item.title
            if col == SourceColumn.DATE:
                return item.upload_date.isoformat() if item.upload_date else ""
            if col == SourceColumn.DURATION:
                return item.duration_formatted or ""
            if col == SourceColumn.AVAILABILITY:
                return _availability_label(item.availability)
            if col == SourceColumn.STATE:
                return _state_label(item.local_state)
        if role == Qt.ItemDataRole.ForegroundRole and col == SourceColumn.AVAILABILITY:
            if item.availability in {
                Availability.PRIVATE,
                Availability.UNAVAILABLE,
                Availability.NEEDS_AUTH,
            }:
                return QColor(theme.ERROR)
            if item.availability in {Availability.UNLISTED}:
                return QColor(theme.WARNING)
        return None

    def setData(
        self,
        index: QModelIndex | QPersistentModelIndex,
        value: object,
        role: int = Qt.ItemDataRole.EditRole,
    ) -> bool:
        if not index.isValid() or index.column() != SourceColumn.SELECTION:
            return False
        if role not in (Qt.ItemDataRole.CheckStateRole, Qt.ItemDataRole.EditRole):
            return False
        row = index.row()
        if not 0 <= row < len(self._items):
            return False
        item = self._items[row]
        if isinstance(value, Qt.CheckState):
            target = value is Qt.CheckState.Checked
        elif isinstance(value, int):
            target = bool(value)
        else:
            return False
        if self._selection.is_selected(item.video_id) is target:
            return True
        self._selection.set_selected(item.video_id, target)
        self.selection_toggled.emit(item.video_id, target)
        return True

    # ------------------------------------------------------------------
    # Selection listener
    # ------------------------------------------------------------------

    def _on_selection_changed(self) -> None:
        new_snapshot = self._selection.selected()
        if new_snapshot == self._last_snapshot:
            return
        previous = self._last_snapshot
        self._last_snapshot = new_snapshot
        changed_ids = previous.symmetric_difference(new_snapshot)
        if not changed_ids:
            return
        changed_rows = sorted(
            row for video_id in changed_ids if (row := self._row_by_id.get(video_id)) is not None
        )
        if not changed_rows:
            return
        top = self.index(changed_rows[0], SourceColumn.SELECTION)
        bottom = self.index(changed_rows[-1], SourceColumn.SELECTION)
        self.dataChanged.emit(top, bottom, [Qt.ItemDataRole.CheckStateRole])


class SourceFilterProxyModel(QSortFilterProxyModel):
    """Combine all filters in a single accept check."""

    filter_state_changed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._state = SourceFilterState()

    def filter_state(self) -> SourceFilterState:
        return self._state

    def set_filter_state(self, state: SourceFilterState) -> None:
        if state == self._state:
            return
        self.beginFilterChange()
        self._state = state
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
        self.filter_state_changed.emit()

    def filterAcceptsRow(  # type: ignore[override]
        self, source_row: int, source_parent: QModelIndex
    ) -> bool:
        model = self.sourceModel()
        if not isinstance(model, SourceTableModel):
            return True
        item = model.item_at(source_row)
        if item is None:
            return False
        return self._accept(item)

    def _accept(self, item: SourceItem) -> bool:
        state = self._state
        if state.text and state.text.casefold() not in item.title.casefold():
            return False
        if state.date_from is not None or state.date_to is not None:
            if item.upload_date is None:
                return False
            if state.date_from is not None and item.upload_date < state.date_from:
                return False
            if state.date_to is not None and item.upload_date > state.date_to:
                return False
        if state.duration_min_seconds is not None and (
            item.duration_seconds is None or item.duration_seconds < state.duration_min_seconds
        ):
            return False
        if state.duration_max_seconds is not None and (
            item.duration_seconds is None or item.duration_seconds > state.duration_max_seconds
        ):
            return False
        if state.availability is not None and item.availability is not state.availability:
            return False
        return state.state is None or item.local_state is state.state

    def visible_items(self, model: SourceTableModel | None = None) -> list[SourceItem]:
        src = model if model is not None else self.sourceModel()
        if not isinstance(src, SourceTableModel):
            return []
        items: list[SourceItem] = []
        for row in range(self.rowCount()):
            idx = self.index(row, 0)
            src_idx = self.mapToSource(idx)
            if not src_idx.isValid():
                continue
            item = src.item_at(src_idx.row())
            if item is not None:
                items.append(item)
        return items


_AVAILABILITY_LABELS: dict[Availability, str] = {
    Availability.UNKNOWN: "—",
    Availability.PUBLIC: "público",
    Availability.PRIVATE: "privado",
    Availability.UNAVAILABLE: "indisponível",
    Availability.UNLISTED: "não listado",
    Availability.PREMIUM_ONLY: "Premium",
    Availability.SUBSCRIBER_ONLY: "membros",
    Availability.NEEDS_AUTH: "requer login",
}


def _availability_label(value: Availability) -> str:
    return _AVAILABILITY_LABELS.get(value, "—")


_STATE_LABELS: dict[LocalItemState, str] = {
    LocalItemState.UNKNOWN: "desconhecido",
    LocalItemState.ANALYZED: "analisado",
    LocalItemState.UNREACHABLE: "inacessível",
}


def _state_label(value: LocalItemState) -> str:
    return _STATE_LABELS.get(value, "—")

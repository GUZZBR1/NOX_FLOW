"""Efficient Qt model/view snapshots for the persistent M6 queue.

This module deliberately consumes presentation DTOs instead of repository
records.  The application composition root is responsible for adapting its
queue facade to these immutable snapshots and for executing every callable
asynchronously.
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from enum import IntEnum

from PySide6.QtCore import (
    QAbstractTableModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QSortFilterProxyModel,
    Qt,
    QTimer,
    Signal,
    Slot,
)

from noxflow.application.queue_view import (
    ActionCompleted,
    OperationFailed,
    PageCompleted,
    QueueCountersSnapshot,
    QueuePageSnapshot,
    QueueRowSnapshot,
    QueueUiFacade,
    RecoveryCompleted,
    RecoveryRowSnapshot,
    RecoverySnapshot,
)
from noxflow.domain.queue import ArtifactKind, ArtifactTaskState, TaskProgress
from noxflow.presentation.theme import state_color

__all__ = (
    "ActionCompleted",
    "OperationFailed",
    "PageCompleted",
    "QueueCountersSnapshot",
    "QueuePageSnapshot",
    "QueueRowSnapshot",
    "QueueUiFacade",
    "RecoveryCompleted",
    "RecoveryRowSnapshot",
    "RecoverySnapshot",
)


class QueueColumn(IntEnum):
    ITEM = 0
    ARTIFACT = 1
    STATE = 2
    ACTION = 3
    PROGRESS = 4
    SIZE = 5
    SPEED = 6
    ATTEMPT = 7
    ERROR = 8


class QueueTableModel(QAbstractTableModel):
    """Lazy, paginated queue model suitable for tens of thousands of rows."""

    page_applied = Signal(object)
    load_failed = Signal(str)
    _page_arrived = Signal(object)
    _page_rejected = Signal(int, int, str)

    def __init__(
        self,
        request_page: Callable[..., None],
        *,
        page_size: int = 200,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        if page_size < 1:
            raise ValueError("page size must be positive")
        self._request_page = request_page
        self._page_size = page_size
        self._rows: list[QueueRowSnapshot] = []
        self._total_rows: int | None = None
        self._generation = 0
        self._pending_offsets: set[int] = set()
        self._prefix_refresh_pending = False
        self._page_arrived.connect(self._apply_page)
        self._page_rejected.connect(self._reject_page)

    @property
    def generation(self) -> int:
        return self._generation

    @property
    def request_in_flight(self) -> bool:
        return bool(self._pending_offsets)

    @property
    def total_rows(self) -> int | None:
        return self._total_rows

    def row_snapshot(self, row: int) -> QueueRowSnapshot | None:
        if 0 <= row < len(self._rows):
            return self._rows[row]
        return None

    def refresh(self) -> None:
        """Invalidate callbacks and reload from the first bounded page."""
        self._generation += 1
        self._pending_offsets.clear()
        self._prefix_refresh_pending = False
        self._load(0, self._page_size)

    def refresh_head(self) -> None:
        """Refresh one bounded page without discarding lazily loaded rows."""
        if 0 in self._pending_offsets:
            return
        self._prefix_refresh_pending = True
        self._load(0, self._page_size)

    def clear(self) -> None:
        self._generation += 1
        self._pending_offsets.clear()
        self._prefix_refresh_pending = False
        self.beginResetModel()
        self._rows.clear()
        self._total_rows = None
        self.endResetModel()

    def rowCount(
        self,
        parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
    ) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(
        self,
        parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
    ) -> int:
        return 0 if parent.isValid() else len(QueueColumn)

    def canFetchMore(
        self,
        parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
    ) -> bool:
        if parent.isValid() or self._pending_offsets:
            return False
        return self._total_rows is None or len(self._rows) < self._total_rows

    def fetchMore(
        self,
        parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
    ) -> None:
        if parent.isValid() or not self.canFetchMore(parent):
            return
        self._load(len(self._rows), self._page_size)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if orientation is not Qt.Orientation.Horizontal or role != Qt.ItemDataRole.DisplayRole:
            return None
        headers = (
            "Item",
            "Tipo",
            "Estado",
            "Ação atual",
            "Progresso",
            "Tamanho",
            "Velocidade",
            "Tentativa",
            "Erro",
        )
        return headers[section] if 0 <= section < len(headers) else None

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if not index.isValid() or not 0 <= index.row() < len(self._rows):
            return None
        row = self._rows[index.row()]
        if role == Qt.ItemDataRole.UserRole:
            return row
        if role == Qt.ItemDataRole.ToolTipRole:
            if row.short_error and row.technical_detail:
                return f"{row.short_error}\n\nDetalhe técnico: {row.technical_detail}"
            return row.short_error or None
        if role == Qt.ItemDataRole.ForegroundRole:
            return _state_colour(row.state)
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        column = QueueColumn(index.column())
        if column is QueueColumn.ITEM:
            if row.total_artifacts:
                return f"{row.item} ({row.completed_artifacts}/{row.total_artifacts} artefatos)"
            return row.item
        if column is QueueColumn.ARTIFACT:
            return _artifact_label(row.artifact)
        if column is QueueColumn.STATE:
            return _state_label(row.state)
        if column is QueueColumn.ACTION:
            return _action_label(row)
        if column is QueueColumn.PROGRESS:
            return _progress_summary(row.progress)
        if column is QueueColumn.SIZE:
            return _progress_size(row.progress)
        if column is QueueColumn.SPEED:
            return _progress_speed(row.progress)
        if column is QueueColumn.ATTEMPT:
            return f"{row.attempt}/{row.max_attempts}"
        return row.short_error or ""

    def _load(self, offset: int, limit: int) -> None:
        if offset in self._pending_offsets:
            return
        generation = self._generation
        self._pending_offsets.add(offset)

        def completed(page: QueuePageSnapshot) -> None:
            with suppress(RuntimeError):
                self._page_arrived.emit(page)

        def failed(callback_generation: int, message: str) -> None:
            with suppress(RuntimeError):
                self._page_rejected.emit(callback_generation, offset, message)

        try:
            self._request_page(
                offset=offset,
                limit=limit,
                generation=generation,
                completed=completed,
                failed=failed,
            )
        except Exception as exc:
            self._pending_offsets.discard(offset)
            if offset == 0:
                self._prefix_refresh_pending = False
            self.load_failed.emit(str(exc) or "Falha ao solicitar a fila.")

    @Slot(object)
    def _apply_page(self, value: object) -> None:
        if not isinstance(value, QueuePageSnapshot) or value.generation != self._generation:
            return
        self._pending_offsets.discard(value.offset)
        if value.offset == 0:
            if self._prefix_refresh_pending:
                self._prefix_refresh_pending = False
                self._apply_prefix(value)
                self.page_applied.emit(value)
                return
            same_size = len(self._rows) == len(value.rows)
            self._total_rows = value.total_rows
            if same_size:
                self._rows[:] = value.rows
                if self._rows:
                    self.dataChanged.emit(
                        self.index(0, 0),
                        self.index(len(self._rows) - 1, len(QueueColumn) - 1),
                    )
            else:
                self.beginResetModel()
                self._rows[:] = value.rows
                self.endResetModel()
            self.page_applied.emit(value)
            return
        if value.offset != len(self._rows):
            return
        self._total_rows = value.total_rows
        if value.rows:
            first = len(self._rows)
            self.beginInsertRows(QModelIndex(), first, first + len(value.rows) - 1)
            self._rows.extend(value.rows)
            self.endInsertRows()
        self.page_applied.emit(value)

    def _apply_prefix(self, value: QueuePageSnapshot) -> None:
        self._total_rows = value.total_rows
        common = min(len(self._rows), len(value.rows))
        if common:
            self._rows[:common] = value.rows[:common]
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(common - 1, len(QueueColumn) - 1),
            )
        if len(value.rows) > len(self._rows):
            first = len(self._rows)
            self.beginInsertRows(QModelIndex(), first, len(value.rows) - 1)
            self._rows.extend(value.rows[first:])
            self.endInsertRows()
        if value.total_rows < len(self._rows):
            first = value.total_rows
            self.beginRemoveRows(QModelIndex(), first, len(self._rows) - 1)
            del self._rows[first:]
            self.endRemoveRows()

    @Slot(int, int, str)
    def _reject_page(self, generation: int, offset: int, message: str) -> None:
        if generation != self._generation:
            return
        self._pending_offsets.discard(offset)
        if offset == 0:
            self._prefix_refresh_pending = False
        self.load_failed.emit(message)


class DownloadsFilterProxyModel(QSortFilterProxyModel):
    """Filter real queue snapshots and continue bounded paging while a filter is active."""

    filter_changed = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._search = ""
        self._states: frozenset[ArtifactTaskState] | None = None
        self._artifact: ArtifactKind | None = None
        self._scan_scheduled = False
        self._scan_timer = QTimer(self)
        self._scan_timer.setSingleShot(True)
        self._scan_timer.timeout.connect(self._scan_next_page)
        self.setDynamicSortFilter(True)
        self.rowsInserted.connect(lambda *_args: self._schedule_scan())
        self.modelReset.connect(self._schedule_scan)

    @property
    def filter_active(self) -> bool:
        return bool(self._search or self._states is not None or self._artifact is not None)

    def set_filters(
        self,
        *,
        search: str = "",
        states: frozenset[ArtifactTaskState] | None = None,
        artifact: ArtifactKind | None = None,
    ) -> None:
        normalized = " ".join(search.casefold().split())
        if (normalized, states, artifact) == (self._search, self._states, self._artifact):
            return
        self._search = normalized
        self._states = states
        self._artifact = artifact
        self.beginFilterChange()
        self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
        self.filter_changed.emit()
        self._schedule_scan()

    def filterAcceptsRow(
        self,
        source_row: int,
        source_parent: QModelIndex | QPersistentModelIndex,
    ) -> bool:
        source = self.sourceModel()
        if not isinstance(source, QueueTableModel):
            return True
        row = source.row_snapshot(source_row)
        if row is None:
            return False
        if self._states is not None and row.state not in self._states:
            return False
        if self._artifact is not None and row.artifact is not self._artifact:
            return False
        if not self._search:
            return True
        searchable = " ".join(
            (
                row.item,
                row.job_id,
                row.task_id,
                _artifact_label(row.artifact),
                _state_label(row.state),
                row.short_error or "",
            )
        ).casefold()
        return self._search in searchable

    def continue_scan(self) -> None:
        """Continue an active full-data search after an asynchronous page arrives."""
        self._schedule_scan()

    def stop_scan(self) -> None:
        self._scan_timer.stop()
        self._scan_scheduled = False

    def _schedule_scan(self) -> None:
        if not self.filter_active or self._scan_scheduled:
            return
        self._scan_scheduled = True
        self._scan_timer.start(0)

    @Slot()
    def _scan_next_page(self) -> None:
        self._scan_scheduled = False
        source = self.sourceModel()
        if (
            self.filter_active
            and isinstance(source, QueueTableModel)
            and source.canFetchMore(QModelIndex())
        ):
            source.fetchMore(QModelIndex())


class RecoveryColumn(IntEnum):
    ITEM = 0
    ARTIFACT = 1
    STATE = 2
    ATTEMPT = 3
    DETAIL = 4


class RecoveryTableModel(QAbstractTableModel):
    """Small selection model for startup-recovery decisions."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._rows: tuple[RecoveryRowSnapshot, ...] = ()

    def set_rows(self, rows: tuple[RecoveryRowSnapshot, ...]) -> None:
        """Update rows without disturbing the view's selection when nothing changed.

        A periodic poll re-delivers the same snapshot far more often than it
        delivers a real change; a naive reset on every tick would clear the
        table's selection roughly once a second, making it impractical to
        select a recovery row and then click an action button.
        """
        if rows == self._rows:
            return
        if len(rows) == len(self._rows):
            self._rows = rows
            self.dataChanged.emit(
                self.index(0, 0),
                self.index(len(rows) - 1, len(RecoveryColumn) - 1),
            )
            return
        self.beginResetModel()
        self._rows = rows
        self.endResetModel()

    def row_snapshot(self, row: int) -> RecoveryRowSnapshot | None:
        return self._rows[row] if 0 <= row < len(self._rows) else None

    def rowCount(
        self,
        parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
    ) -> int:
        return 0 if parent.isValid() else len(self._rows)

    def columnCount(
        self,
        parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
    ) -> int:
        return 0 if parent.isValid() else len(RecoveryColumn)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if orientation is not Qt.Orientation.Horizontal or role != Qt.ItemDataRole.DisplayRole:
            return None
        headers = ("Item", "Artefato", "Estado", "Tentativa", "Diagnóstico")
        return headers[section] if 0 <= section < len(headers) else None

    def data(
        self,
        index: QModelIndex | QPersistentModelIndex,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> object:
        if not index.isValid() or not 0 <= index.row() < len(self._rows):
            return None
        row = self._rows[index.row()]
        if role == Qt.ItemDataRole.UserRole:
            return row
        if role != Qt.ItemDataRole.DisplayRole:
            return None
        column = RecoveryColumn(index.column())
        values: tuple[object, ...] = (
            row.item,
            _artifact_label(row.artifact),
            _state_label(row.state),
            str(row.attempt),
            row.detail,
        )
        return values[column]


def _artifact_label(kind: ArtifactKind) -> str:
    return {
        ArtifactKind.TRANSCRIPT: "Transcrição",
        ArtifactKind.VIDEO: "Vídeo",
        ArtifactKind.AUDIO: "MP3",
    }[kind]


def _state_label(state: ArtifactTaskState) -> str:
    return {
        ArtifactTaskState.PENDING: "Pendente",
        ArtifactTaskState.READY: "Pronto",
        ArtifactTaskState.RUNNING: "Em execução",
        ArtifactTaskState.RETRY_WAIT: "Aguardando nova tentativa",
        ArtifactTaskState.PAUSED: "Pausado",
        ArtifactTaskState.COMPLETED: "Concluído",
        ArtifactTaskState.SKIPPED_DUPLICATE: "Duplicado íntegro",
        ArtifactTaskState.FAILED: "Falhou",
        ArtifactTaskState.CANCELLED: "Cancelado",
        ArtifactTaskState.INTERRUPTED: "Interrompido",
    }[state]


def _state_colour(state: ArtifactTaskState) -> object:
    return state_color(state.value)


def _action_label(row: QueueRowSnapshot) -> str:
    noun = _artifact_label(row.artifact).casefold()
    return {
        ArtifactTaskState.PENDING: f"Aguardando {noun}",
        ArtifactTaskState.READY: f"Preparando {noun}",
        ArtifactTaskState.RUNNING: f"Processando {noun}",
        ArtifactTaskState.RETRY_WAIT: "Aguardando nova tentativa",
        ArtifactTaskState.PAUSED: "Aguardando retomada",
        ArtifactTaskState.COMPLETED: f"Concluído: {_artifact_label(row.artifact)}",
        ArtifactTaskState.SKIPPED_DUPLICATE: "Arquivo íntegro já existente",
        ArtifactTaskState.FAILED: "Requer atenção",
        ArtifactTaskState.CANCELLED: "Nenhuma ação em andamento",
        ArtifactTaskState.INTERRUPTED: "Aguardando recuperação",
    }[row.state]


def _progress_summary(progress: TaskProgress | None) -> str:
    if progress is None:
        return "—"
    parts: list[str] = []
    if progress.fraction is not None:
        parts.append(f"{progress.fraction * 100:.1f}%")
    if progress.completed_bytes is not None:
        if progress.total_bytes is None:
            parts.append(_format_bytes(progress.completed_bytes))
        else:
            parts.append(
                f"{_format_bytes(progress.completed_bytes)}/{_format_bytes(progress.total_bytes)}"
            )
    if progress.speed_bytes_per_second is not None:
        parts.append(f"{_format_bytes(progress.speed_bytes_per_second)}/s")
    if progress.eta_seconds is not None:
        parts.append(f"ETA {_format_duration(progress.eta_seconds)}")
    return " · ".join(parts) if parts else "—"


def _progress_size(progress: TaskProgress | None) -> str:
    if progress is None or progress.completed_bytes is None:
        return "—"
    if progress.completed_bytes is not None:
        if progress.total_bytes is None:
            return _format_bytes(progress.completed_bytes)
        return f"{_format_bytes(progress.completed_bytes)} / {_format_bytes(progress.total_bytes)}"
    return "—"


def _progress_speed(progress: TaskProgress | None) -> str:
    if progress is None or progress.speed_bytes_per_second is None:
        return "—"
    value = f"{_format_bytes(progress.speed_bytes_per_second)}/s"
    if progress.eta_seconds is not None:
        value += f" · {_format_duration(progress.eta_seconds)} restantes"
    return value


def _format_bytes(value: int | float) -> str:
    number = float(value)
    units = ("B", "KiB", "MiB", "GiB", "TiB")
    unit = units[0]
    for candidate in units:
        unit = candidate
        if number < 1024 or candidate == units[-1]:
            break
        number /= 1024
    return f"{number:.0f} {unit}" if unit == "B" else f"{number:.1f} {unit}"


def _format_duration(seconds: float) -> str:
    rounded = max(0, round(seconds))
    minutes, remainder = divmod(rounded, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:d}:{minutes:02d}:{remainder:02d}" if hours else f"{minutes:d}:{remainder:02d}"

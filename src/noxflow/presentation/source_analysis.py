"""Source analysis panel (playlist/canal)."""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import suppress
from datetime import date

from PySide6.QtCore import (
    QDate,
    QObject,
    QThread,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSpinBox,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from noxflow.application.source_analysis import SourceAnalysis, SourceAnalysisResult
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
from noxflow.domain.source_url import SourceUrlError
from noxflow.domain.source_url import parse as parse_source
from noxflow.domain.video import Availability, VideoUrlError
from noxflow.presentation.output_selector import OutputSelector
from noxflow.presentation.source_selection_bar import SourceSelectionBar
from noxflow.presentation.source_table_model import (
    SourceColumn,
    SourceFilterProxyModel,
    SourceFilterState,
    SourceTableModel,
)
from noxflow.presentation.theme import icon as themed_icon

_LOG = logging.getLogger(__name__)

# Threshold (in items) above which "select whole source" requires
# confirmation. The threshold is intentionally low: even a few hundred
# items should never be selected by accident.
_LARGE_SOURCE_THRESHOLD: int = 50


# ----------------------------------------------------------------------
# Worker
# ----------------------------------------------------------------------


class _SourceAnalysisWorker(QObject):
    items_ready = Signal(tuple, int)
    completed = Signal(object, int)
    failed = Signal(object, int)
    finished = Signal()

    def __init__(
        self,
        use_case: SourceAnalysis,
        source: SourceRef,
        generation: int,
    ) -> None:
        super().__init__()
        self._use_case = use_case
        self._source = source
        self._generation = generation

    @Slot()
    def run(self) -> None:
        def on_batch(batch: tuple[SourceItem, ...]) -> None:
            self.items_ready.emit(batch, self._generation)

        try:
            result = self._use_case.analyze(source=self._source, on_batch=on_batch)
        except SourceAnalysisError as exc:
            if exc.technical_detail:
                _LOG.warning(
                    "Falha externa na análise de origem (%s): %s",
                    exc.code.value,
                    exc.technical_detail,
                )
            self.failed.emit(exc, self._generation)
            self.finished.emit()
            return
        except Exception:
            _LOG.exception("Falha interna inesperada na análise de origem")
            self.failed.emit(
                SourceAnalysisError(
                    code=SourceAnalysisErrorCode.INTERNAL,
                    user_message="Ocorreu uma falha interna durante a análise.",
                ),
                self._generation,
            )
            self.finished.emit()
            return
        self.completed.emit(result, self._generation)
        self.finished.emit()


# ----------------------------------------------------------------------
# Panel
# ----------------------------------------------------------------------


class SourceAnalysisPanel(QWidget):
    """Top-level widget: URL input, table, filters, selection bar."""

    state_changed = Signal(object)
    entry_activated = Signal()
    selection_summary_changed = Signal(int, int, int, int)  # visible, vis_sel, total_sel, analyzed
    shutdown_completed = Signal()

    def __init__(
        self,
        use_case: SourceAnalysis,
        selection: SelectionModel,
        *,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("sourceAnalysisPanel")
        self._use_case = use_case
        self._selection = selection
        self._generation = 0
        self._thread: QThread | None = None
        self._worker: _SourceAnalysisWorker | None = None
        self._state: SourceAnalysisState = SourceAnalysisState.IDLE
        self._close_after_shutdown = False
        self._current_source: SourceRef | None = None
        self._flow_dispatch: Callable[[str], bool] | None = None
        self.output_selector: OutputSelector | None = None

        # ---------- model layer ----------
        self._table_model = SourceTableModel(selection, self)
        self._proxy = SourceFilterProxyModel(self)
        self._proxy.setSourceModel(self._table_model)
        self._selection.add_listener(self._refresh_counts)

        # ---------- top ----------
        self.url_input = QLineEdit()
        self.url_input.setObjectName("sourceUrl")
        self.url_input.setAccessibleName("URL da playlist ou canal")
        self.url_input.setPlaceholderText(
            "https://www.youtube.com/playlist?list=… ou /channel/… ou /@user"
        )
        self.analyze_button = QPushButton("Analisar")
        self.analyze_button.setObjectName("analyzeSource")
        self.analyze_button.setAccessibleName("Analisar playlist ou canal")
        self.analyze_button.setProperty("primary", True)
        self.analyze_button.setIcon(themed_icon("ri.search-line", on_accent=True))
        self.cancel_button = QPushButton("Cancelar")
        self.cancel_button.setObjectName("cancelSource")
        self.cancel_button.setAccessibleName("Cancelar análise da origem")
        self.cancel_button.setProperty("danger", True)
        self.cancel_button.setIcon(themed_icon("ri.close-line", on_danger=True))
        self.clear_button = QPushButton("Nova análise")
        self.clear_button.setObjectName("clearSource")
        self.clear_button.setAccessibleName("Iniciar nova análise de origem")
        self.clear_button.setIcon(themed_icon("ri.refresh-line"))
        self.status_label = QLabel("Informe a URL de uma playlist ou canal.")
        self.status_label.setObjectName("sourceStatus")
        self.status_label.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setObjectName("sourceProgress")
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)

        top_form = QFormLayout()
        top_form.addRow("URL", self.url_input)
        top_buttons = QHBoxLayout()
        for btn in (self.analyze_button, self.cancel_button, self.clear_button):
            top_buttons.addWidget(btn)
        top_buttons.addStretch(1)
        top_buttons.addWidget(self.progress)

        # ---------- filters ----------
        self.title_filter = QLineEdit()
        self.title_filter.setObjectName("filterTitle")
        self.title_filter.setPlaceholderText("Buscar no título…")
        self.date_from = QDateEdit()
        self.date_from.setCalendarPopup(True)
        self.date_from.setObjectName("filterDateFrom")
        self.date_from.setDate(QDate(2005, 1, 1))
        self.date_to = QDateEdit()
        self.date_to.setCalendarPopup(True)
        self.date_to.setObjectName("filterDateTo")
        self.date_to.setDate(QDate.currentDate())
        self.date_checkbox = QCheckBox("Filtrar por data")
        self.date_checkbox.setObjectName("filterDateEnabled")
        self.duration_min = QSpinBox()
        self.duration_min.setObjectName("filterDurationMin")
        self.duration_min.setRange(0, 99_999)
        self.duration_min.setSuffix(" s")
        self.duration_min.setSpecialValueText("—")
        self.duration_max = QSpinBox()
        self.duration_max.setObjectName("filterDurationMax")
        self.duration_max.setRange(0, 99_999)
        self.duration_max.setSuffix(" s")
        self.duration_max.setSpecialValueText("—")
        self.availability_combo = QComboBox()
        self.availability_combo.setObjectName("filterAvailability")
        self.availability_combo.addItem("Qualquer", None)
        for availability_member in Availability:
            self.availability_combo.addItem(availability_member.value, availability_member)
        self.state_combo = QComboBox()
        self.state_combo.setObjectName("filterState")
        self.state_combo.addItem("Qualquer", None)
        for state_member in LocalItemState:
            self.state_combo.addItem(state_member.value, state_member)

        filters_layout = QFormLayout()
        filters_layout.addRow("Título contém", self.title_filter)
        date_row = QHBoxLayout()
        date_row.addWidget(self.date_checkbox)
        date_row.addWidget(QLabel("de"))
        date_row.addWidget(self.date_from)
        date_row.addWidget(QLabel("até"))
        date_row.addWidget(self.date_to)
        date_row.addStretch(1)
        filters_layout.addRow("Data", _wrap(date_row))
        duration_row = QHBoxLayout()
        duration_row.addWidget(QLabel("min"))
        duration_row.addWidget(self.duration_min)
        duration_row.addWidget(QLabel("s   max"))
        duration_row.addWidget(self.duration_max)
        duration_row.addWidget(QLabel("s"))
        duration_row.addStretch(1)
        filters_layout.addRow("Duração", _wrap(duration_row))
        filters_layout.addRow("Disponibilidade", self.availability_combo)
        filters_layout.addRow("Estado local", self.state_combo)

        # ---------- table ----------
        self.table = QTableView()
        self.table.setObjectName("sourceTable")
        self.table.setAccessibleName("Itens encontrados na origem")
        self.table.setModel(self._proxy)
        self.table.setSelectionBehavior(QTableView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QTableView.EditTrigger.NoEditTriggers)
        self.table.verticalHeader().setVisible(False)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(SourceColumn.SELECTION, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(SourceColumn.POSITION, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(SourceColumn.TITLE, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(SourceColumn.DATE, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(SourceColumn.DURATION, QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(
            SourceColumn.AVAILABILITY, QHeaderView.ResizeMode.ResizeToContents
        )
        header.setSectionResizeMode(SourceColumn.STATE, QHeaderView.ResizeMode.ResizeToContents)
        self._table_model.dataChanged.connect(self._on_data_changed)
        self._table_model.modelReset.connect(self._refresh_counts)
        self._table_model.rowsInserted.connect(self._refresh_counts)

        # ---------- selection bar ----------
        self.selection_bar = SourceSelectionBar(selection, self)
        self.selection_bar.select_all_visible_requested.connect(self._select_all_visible)
        self.selection_bar.select_all_source_requested.connect(self._select_all_source)
        self.selection_bar.clear_all_requested.connect(self._clear_all)
        self.selection_bar.clear_visible_requested.connect(self._clear_visible)

        # ---------- assembly ----------
        self._body_layout = QVBoxLayout(self)
        self._body_layout.addLayout(top_form)
        self._body_layout.addLayout(top_buttons)
        self._body_layout.addWidget(self.status_label)
        self._body_layout.addLayout(filters_layout)
        self._body_layout.addWidget(self.table, 1)
        self._body_layout.addWidget(self.selection_bar)

        # ---------- signals ----------
        self.analyze_button.clicked.connect(self.start_analysis)
        self.cancel_button.clicked.connect(self.cancel_analysis)
        self.clear_button.clicked.connect(self.clear)
        self.url_input.returnPressed.connect(self.start_analysis)
        self.url_input.textChanged.connect(self._notify_entry_activated)
        self.title_filter.textChanged.connect(self._on_filter_changed)
        self.date_checkbox.toggled.connect(self._on_filter_changed)
        self.date_from.dateChanged.connect(self._on_filter_changed)
        self.date_to.dateChanged.connect(self._on_filter_changed)
        self.duration_min.valueChanged.connect(self._on_filter_changed)
        self.duration_max.valueChanged.connect(self._on_filter_changed)
        self.availability_combo.currentIndexChanged.connect(self._on_filter_changed)
        self.state_combo.currentIndexChanged.connect(self._on_filter_changed)
        self._proxy.filter_state_changed.connect(self._refresh_counts)
        self._proxy.rowsInserted.connect(self._refresh_counts)
        self._proxy.rowsRemoved.connect(self._refresh_counts)
        self._proxy.modelReset.connect(self._refresh_counts)
        self._proxy.layoutChanged.connect(self._refresh_counts)

        self._apply_state(SourceAnalysisState.IDLE)
        self._refresh_counts()

    @Slot(str)
    def _notify_entry_activated(self, value: str) -> None:
        if value:
            self.entry_activated.emit()

    # ------------------------------------------------------------------
    # Public API used by the window (main window)
    # ------------------------------------------------------------------

    def start_analysis(self) -> None:
        if self._flow_dispatch is not None:
            self._flow_dispatch(self.url_input.text())
            return
        self._start_analysis()

    def _start_analysis(self) -> None:
        if self._is_running():
            return
        try:
            source = parse_source(self.url_input.text())
        except (SourceUrlError, VideoUrlError) as exc:
            self._fail_validation(str(exc))
            return
        if source.kind is SourceKind.VIDEO:
            self._fail_validation("Use a área de vídeo individual para esta URL.")
            return
        try:
            self._use_case.prepare()
        except SourceAnalysisError as exc:
            self._fail_validation(exc.user_message)
            return
        self._apply_state(SourceAnalysisState.VALIDATING)
        self._table_model.clear()
        self._selection.clear()
        self._current_source = source
        kind_label = "playlist" if source.kind.value == "playlist" else "canal"
        self.status_label.setText(f"Analisando {kind_label}…")

        self._generation += 1
        generation = self._generation
        thread = QThread(self)
        worker = _SourceAnalysisWorker(self._use_case, source, generation)
        worker.moveToThread(thread)
        thread.setProperty("sourceGeneration", generation)
        thread.started.connect(worker.run)
        worker.items_ready.connect(self._on_items)
        worker.completed.connect(self._on_completed)
        worker.failed.connect(self._on_failed)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._on_thread_done)
        self._thread = thread
        self._worker = worker
        self._apply_state(SourceAnalysisState.ANALYZING)
        thread.start()
        self._apply_controls()

    def analyze_url(self, url: str) -> bool:
        if self.is_busy():
            return False
        self.url_input.setText(url)
        self._start_analysis()
        return self._state in {
            SourceAnalysisState.ANALYZING,
            SourceAnalysisState.PARTIAL,
        }

    @property
    def state(self) -> SourceAnalysisState:
        return self._state

    def is_busy(self) -> bool:
        return self._is_running()

    def set_flow_dispatch(self, dispatch: Callable[[str], bool]) -> None:
        self._flow_dispatch = dispatch

    def cancel_analysis(self) -> None:
        if not self._is_running() or self._state is SourceAnalysisState.CANCELLING:
            return
        self._apply_state(SourceAnalysisState.CANCELLING)
        self._use_case.cancel()

    def clear(self) -> None:
        if self._is_running():
            return
        self._generation += 1
        self._table_model.clear()
        self._selection.clear()
        self._current_source = None
        self.url_input.clear()
        self.status_label.setText("Informe a URL de uma playlist ou canal.")
        self._apply_state(SourceAnalysisState.IDLE)

    def attach_output_selector(self, selector: OutputSelector) -> None:
        """Embed the unified Legenda/Vídeo/Áudio chooser below the selection bar."""
        self.output_selector = selector
        self._body_layout.addWidget(selector)

    def selected_items(self) -> tuple[SourceItem, ...]:
        """Return selected M3 items without coupling consumers to the table model."""

        selected = self._selection.selected()
        return tuple(item for item in self._table_model.items() if item.video_id in selected)

    def shutdown(self) -> bool:
        thread = self._thread
        if thread is None or not thread.isRunning():
            return True
        self.cancel_analysis()
        self._generation += 1
        worker = self._worker
        if worker is not None:
            with suppress(RuntimeError):
                worker.items_ready.disconnect(self._on_items)
            with suppress(RuntimeError):
                worker.completed.disconnect(self._on_completed)
            with suppress(RuntimeError):
                worker.failed.disconnect(self._on_failed)
        thread.requestInterruption()
        thread.quit()
        return False

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self.shutdown():
            self._close_after_shutdown = True
            event.ignore()
            return
        event.accept()
        super().closeEvent(event)

    # ------------------------------------------------------------------
    # Internal slots
    # ------------------------------------------------------------------

    @Slot(tuple, int)
    def _on_items(self, batch: tuple[SourceItem, ...], generation: int) -> None:
        # Filtering by the use-case generation prevents late batches from
        # polluting a newer analysis.
        if generation != self._generation or not self._is_running():
            return
        self._table_model.append_items(batch)
        # If we were still in CANCELLING and items are still arriving,
        # that means cancellation hadn't fully kicked in. Stay in the
        # partial state so the user sees results.
        if self._state is SourceAnalysisState.ANALYZING:
            self._apply_state(SourceAnalysisState.PARTIAL)
        self._apply_controls()

    @Slot(object, int)
    def _on_completed(self, result: object, generation: int) -> None:
        if generation != self._generation:
            return
        if not isinstance(result, SourceAnalysisResult):
            self._on_failed(None, generation)
            return
        if result.state is SourceAnalysisState.COMPLETED:
            self._apply_state(SourceAnalysisState.COMPLETED)
            self.status_label.setText("Análise concluída.")
        elif result.state is SourceAnalysisState.CANCELLED_PARTIAL:
            self._apply_state(SourceAnalysisState.CANCELLED_PARTIAL)
            self.status_label.setText("Análise cancelada (parcial).")
        elif result.state is SourceAnalysisState.RECOVERABLE_ERROR:
            self._apply_state(SourceAnalysisState.RECOVERABLE_ERROR)
            self.status_label.setText(
                result.error.user_message
                if result.error is not None
                else "A análise terminou de forma incompleta."
            )
        elif result.error is not None:
            self._on_failed(result.error, generation)
            return
        self._apply_controls()

    @Slot(object, int)
    def _on_failed(self, error: object, generation: int) -> None:
        if generation != self._generation:
            return
        message = (
            error.user_message
            if isinstance(error, SourceAnalysisError)
            else "Não foi possível analisar esta origem."
        )
        self.status_label.setText(message)
        self._apply_state(SourceAnalysisState.FATAL_ERROR)
        self._apply_controls()

    @Slot()
    def _on_thread_done(self) -> None:
        sender = self.sender()
        if not isinstance(sender, QThread):
            return
        thread = sender
        thread.deleteLater()
        if self._thread is not thread:
            return
        was_cancelling = self._state is SourceAnalysisState.CANCELLING
        self._thread = None
        self._worker = None
        if was_cancelling:
            self.status_label.setText("Análise cancelada (parcial).")
            self._apply_state(SourceAnalysisState.CANCELLED_PARTIAL)
        self._apply_controls()
        self.shutdown_completed.emit()
        if self._close_after_shutdown:
            self._close_after_shutdown = False
            QTimer.singleShot(0, self.close)

    @Slot()
    def _on_data_changed(self, *args: object) -> None:
        # ``dataChanged`` does not change row count; we just refresh counts.
        self._refresh_counts()

    @Slot()
    def _on_filter_changed(self) -> None:
        text = self.title_filter.text().strip()
        date_from: date | None = None
        date_to: date | None = None
        if self.date_checkbox.isChecked():
            df = self.date_from.date()
            dt = self.date_to.date()
            if df.isValid() and dt.isValid():
                date_from = date(df.year(), df.month(), df.day())
                date_to = date(dt.year(), dt.month(), dt.day())
        dur_min = self.duration_min.value() or None
        dur_max = self.duration_max.value() or None
        availability = self.availability_combo.currentData()
        state = self.state_combo.currentData()
        new_state = SourceFilterState(
            text=text,
            date_from=date_from,
            date_to=date_to,
            duration_min_seconds=float(dur_min) if dur_min else None,
            duration_max_seconds=float(dur_max) if dur_max else None,
            availability=availability,
            state=state,
        )
        self._proxy.set_filter_state(new_state)

    @Slot()
    def _refresh_counts(self) -> None:
        visible = self._proxy.rowCount()
        total = self._table_model.rowCount()
        visible_items = self._proxy.visible_items(self._table_model)
        visible_ids = [it.video_id for it in visible_items]
        visible_selected = self._selection.selected_visible(visible_ids)
        total_selected = self._selection.total_selected()
        self.selection_bar.update_counts(
            analyzed=total,
            visible=visible,
            visible_selected=visible_selected,
            total_selected=total_selected,
        )
        self.selection_summary_changed.emit(visible, visible_selected, total_selected, total)

    # ------------------------------------------------------------------
    # Selection actions
    # ------------------------------------------------------------------

    def _select_all_visible(self) -> None:
        ids = [it.video_id for it in self._proxy.visible_items(self._table_model)]
        self._selection.select_visible(ids)
        self._refresh_counts()

    def _select_all_source(self) -> None:
        ids = [it.video_id for it in self._table_model.items()]
        if len(ids) > _LARGE_SOURCE_THRESHOLD:
            confirmed = QMessageBox.question(
                self,
                "Confirmar seleção completa",
                (f"Esta ação selecionará {len(ids)} itens da origem atual. Deseja continuar?"),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if confirmed is not QMessageBox.StandardButton.Yes:
                return
        self._selection.select_all(ids)
        self._refresh_counts()

    def _clear_all(self) -> None:
        self._selection.clear()
        self._refresh_counts()

    def _clear_visible(self) -> None:
        ids = [it.video_id for it in self._proxy.visible_items(self._table_model)]
        self._selection.clear_visible(ids)
        self._refresh_counts()

    # ------------------------------------------------------------------
    # State helpers
    # ------------------------------------------------------------------

    def _is_running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.isRunning()

    def _fail_validation(self, message: str) -> None:
        self.status_label.setText(message)
        self._apply_state(SourceAnalysisState.FATAL_ERROR)
        self._apply_controls()

    def _apply_state(self, state: SourceAnalysisState) -> None:
        self._state = state
        if state is SourceAnalysisState.VALIDATING:
            self.status_label.setText("Validando URL…")
        elif state is SourceAnalysisState.ANALYZING:
            self.status_label.setText(self.status_label.text() or "Analisando…")
        elif state is SourceAnalysisState.CANCELLING:
            self.status_label.setText("Cancelando…")
        self._apply_controls()
        self.state_changed.emit(state)

    def _apply_controls(self) -> None:
        active = self._state in {
            SourceAnalysisState.VALIDATING,
            SourceAnalysisState.ANALYZING,
            SourceAnalysisState.PARTIAL,
            SourceAnalysisState.CANCELLING,
        }
        self.url_input.setEnabled(not active)
        self.analyze_button.setEnabled(not active)
        self.cancel_button.setEnabled(
            self._state in {SourceAnalysisState.ANALYZING, SourceAnalysisState.PARTIAL}
            and self._is_running()
        )
        self.clear_button.setEnabled(not active)
        self.progress.setVisible(active)


def _wrap(layout: QHBoxLayout) -> QWidget:
    """Wrap a layout in a QWidget for use inside a QFormLayout row."""
    w = QWidget()
    w.setLayout(layout)
    return w

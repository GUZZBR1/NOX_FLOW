"""Responsive Downloads page backed by the persistent M6 queue."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from typing import cast

from PySide6.QtCore import (
    QItemSelectionModel,
    QModelIndex,
    QObject,
    QPersistentModelIndex,
    QRect,
    QSize,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import QColor, QKeySequence, QPainter, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListView,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from noxflow.domain.queue import ArtifactKind, ArtifactTaskState, RecoveryAction
from noxflow.presentation.collapsible_section import CollapsibleSection
from noxflow.presentation.queue_model import (
    DownloadsFilterProxyModel,
    QueueCountersSnapshot,
    QueuePageSnapshot,
    QueueRowSnapshot,
    QueueTableModel,
    QueueUiFacade,
    RecoveryRowSnapshot,
    RecoverySnapshot,
    RecoveryTableModel,
)
from noxflow.presentation.queue_model import _action_label as action_label
from noxflow.presentation.queue_model import _artifact_label as artifact_label
from noxflow.presentation.queue_model import _progress_size as progress_size
from noxflow.presentation.queue_model import _progress_speed as progress_speed
from noxflow.presentation.queue_model import _state_colour as state_colour
from noxflow.presentation.queue_model import _state_label as state_label
from noxflow.presentation.theme import (
    ACCENT,
    BORDER_STRONG,
    ERROR,
    SURFACE,
    SURFACE_RAISED,
    TEXT,
    TEXT_MUTED,
)
from noxflow.presentation.theme import icon as themed_icon


class _DownloadCardDelegate(QStyledItemDelegate):
    """Paint each queued item as a compact progress card (no per-row widgets)."""

    CARD_HEIGHT = 92
    _MARGIN = 6
    _PADDING = 14

    def sizeHint(
        self, option: QStyleOptionViewItem, index: QModelIndex | QPersistentModelIndex
    ) -> QSize:
        width = option.rect.width() if option.rect.width() > 0 else 240
        return QSize(width, self.CARD_HEIGHT)

    def paint(
        self,
        painter: QPainter,
        option: QStyleOptionViewItem,
        index: QModelIndex | QPersistentModelIndex,
    ) -> None:
        row = index.data(Qt.ItemDataRole.UserRole)
        if not isinstance(row, QueueRowSnapshot):
            super().paint(painter, option, index)
            return
        painter.save()
        try:
            self._paint_card(painter, option, row)
        finally:
            painter.restore()

    def _paint_card(
        self, painter: QPainter, option: QStyleOptionViewItem, row: QueueRowSnapshot
    ) -> None:
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        rect = option.rect.adjusted(
            self._MARGIN, self._MARGIN // 2, -self._MARGIN, -self._MARGIN // 2
        )
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QColor(ACCENT if selected else BORDER_STRONG))
        painter.setBrush(QColor(SURFACE_RAISED))
        painter.drawRoundedRect(rect, 10, 10)

        left = rect.left() + self._PADDING
        width = rect.width() - 2 * self._PADDING
        title_rect = QRect(left, rect.top() + 10, width, 18)
        font = painter.font()
        font.setBold(True)
        painter.setFont(font)
        painter.setPen(QColor(TEXT))
        painter.drawText(
            title_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            painter.fontMetrics().elidedText(row.item, Qt.TextElideMode.ElideRight, width),
        )

        font.setBold(False)
        painter.setFont(font)
        status_rect = QRect(left, rect.top() + 30, width, 16)
        percent = _percent_text(row)
        painter.setPen(QColor(TEXT_MUTED))
        painter.drawText(
            status_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            action_label(row),
        )
        if percent:
            painter.drawText(
                status_rect,
                int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter),
                percent,
            )

        bar_rect = QRect(left, rect.top() + 52, width, 8)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(SURFACE))
        painter.drawRoundedRect(bar_rect, 4, 4)
        fraction = row.progress.fraction if row.progress is not None else None
        if fraction is not None:
            filled = QRect(bar_rect)
            filled.setWidth(
                max(
                    0, min(bar_rect.width(), round(bar_rect.width() * max(0.0, min(fraction, 1.0))))
                )
            )
            painter.setBrush(state_colour(row.state))
            painter.drawRoundedRect(filled, 4, 4)

        detail_rect = QRect(left, rect.top() + 68, width, 16)
        if row.short_error:
            painter.setPen(QColor(ERROR))
            detail = row.short_error
        else:
            painter.setPen(QColor(TEXT_MUTED))
            size_text = progress_size(row.progress)
            speed_text = progress_speed(row.progress)
            detail = " · ".join(part for part in (size_text, speed_text) if part and part != "—")
        painter.drawText(
            detail_rect,
            int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
            painter.fontMetrics().elidedText(detail, Qt.TextElideMode.ElideRight, width),
        )


def _percent_text(row: QueueRowSnapshot) -> str:
    if row.progress is None or row.progress.fraction is None:
        return ""
    return f"{row.progress.fraction * 100:.0f}%"


class _CallbackBridge(QObject):
    recovery_arrived = Signal(object)
    recovery_failed = Signal(int, str)
    action_finished = Signal(int, object)
    operation_failed = Signal(int, str)


class QueuePanel(QWidget):
    """Downloads UI; scheduling and retry decisions stay in application."""

    state_changed = Signal()
    action_completed = Signal(str)

    def __init__(
        self,
        facade: QueueUiFacade,
        *,
        page_size: int = 200,
        refresh_interval_ms: int = 1000,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        if refresh_interval_ms < 100:
            raise ValueError("refresh interval must be at least 100 ms")
        self.setObjectName("queuePanel")
        self._facade = facade
        self._bridge = _CallbackBridge(self)
        self._action_generation = 0
        self._recovery_generation = 0
        self._recovery_in_flight = False
        self._action_pending = False
        self._paused = False
        self._counters = QueueCountersSnapshot()

        self.model = QueueTableModel(facade.request_page, page_size=page_size, parent=self)
        self.filter_model = DownloadsFilterProxyModel(self)
        self.filter_model.setSourceModel(self.model)
        self.recovery_model = RecoveryTableModel(self)
        self._build_ui()

        self.model.page_applied.connect(self._page_applied)
        self.model.page_applied.connect(lambda _value: self.filter_model.continue_scan())
        self.model.load_failed.connect(self._show_error)
        self.filter_model.filter_changed.connect(self._filter_changed)
        self.filter_model.rowsInserted.connect(lambda *_args: self._sync_results_state())
        self.filter_model.rowsRemoved.connect(lambda *_args: self._sync_results_state())
        self.filter_model.modelReset.connect(self._sync_results_state)
        self._bridge.recovery_arrived.connect(self._recovery_arrived)
        self._bridge.recovery_failed.connect(self._recovery_failed)
        self._bridge.action_finished.connect(self._action_finished)
        self._bridge.operation_failed.connect(self._operation_failed)
        self.queue_list.selectionModel().selectionChanged.connect(self._selection_changed)
        self.recovery_table.selectionModel().selectionChanged.connect(
            self._recovery_selection_changed
        )

        self._refresh_timer = QTimer(self)
        self._refresh_timer.setInterval(refresh_interval_ms)
        self._refresh_timer.timeout.connect(self._periodic_refresh)
        self._refresh_timer.start()
        QTimer.singleShot(0, self.refresh)

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        description = QLabel(
            "Acompanhe o processamento, corrija falhas e controle os downloads em andamento."
        )
        description.setObjectName("downloadsDescription")
        description.setWordWrap(True)
        description.setProperty("role", "muted")
        layout.addWidget(description)

        counters = QGridLayout()
        counters.setHorizontalSpacing(16)
        self.pending_label = QLabel("Pendentes: 0")
        self.running_label = QLabel("Em execução: 0")
        self.completed_label = QLabel("Concluídos: 0")
        self.failed_label = QLabel("Falharam: 0")
        self.cancelled_label = QLabel("Cancelados: 0")
        for index, label in enumerate(
            (
                self.pending_label,
                self.running_label,
                self.completed_label,
                self.failed_label,
                self.cancelled_label,
            )
        ):
            label.setObjectName("downloadsCounter")
            counters.addWidget(label, index // 3, index % 3)
        counters.setColumnStretch(3, 1)
        layout.addLayout(counters)

        filters = QGridLayout()
        search_label = QLabel("&Buscar")
        self.search_edit = QLineEdit()
        self.search_edit.setObjectName("downloadsSearch")
        self.search_edit.setPlaceholderText("Título, estado, erro ou identificador")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.setAccessibleName("Buscar downloads")
        self.search_edit.setAccessibleDescription(
            "Filtra os downloads reais; páginas adicionais são consultadas em blocos de 200."
        )
        search_label.setBuddy(self.search_edit)
        self.state_filter = QComboBox()
        self.state_filter.setObjectName("downloadsStateFilter")
        self.state_filter.setAccessibleName("Filtrar por estado")
        self.state_filter.addItem("Todos os estados", None)
        self.state_filter.addItem(
            "Ativos",
            frozenset(
                {
                    ArtifactTaskState.PENDING,
                    ArtifactTaskState.READY,
                    ArtifactTaskState.RUNNING,
                    ArtifactTaskState.RETRY_WAIT,
                    ArtifactTaskState.PAUSED,
                }
            ),
        )
        self.state_filter.addItem(
            "Concluídos",
            frozenset({ArtifactTaskState.COMPLETED, ArtifactTaskState.SKIPPED_DUPLICATE}),
        )
        self.state_filter.addItem("Com falha", frozenset({ArtifactTaskState.FAILED}))
        self.state_filter.addItem("Cancelados", frozenset({ArtifactTaskState.CANCELLED}))
        self.artifact_filter = QComboBox()
        self.artifact_filter.setObjectName("downloadsArtifactFilter")
        self.artifact_filter.setAccessibleName("Filtrar por tipo")
        self.artifact_filter.addItem("Todos os tipos", None)
        self.artifact_filter.addItem("Vídeo", ArtifactKind.VIDEO)
        self.artifact_filter.addItem("MP3", ArtifactKind.AUDIO)
        self.artifact_filter.addItem("Transcrição", ArtifactKind.TRANSCRIPT)
        filters.addWidget(search_label, 0, 0)
        filters.addWidget(self.search_edit, 0, 1, 1, 3)
        filters.addWidget(self.state_filter, 1, 1)
        filters.addWidget(self.artifact_filter, 1, 2)
        filters.setColumnStretch(3, 1)
        layout.addLayout(filters)

        controls = QGridLayout()
        controls.setHorizontalSpacing(8)
        controls.setVerticalSpacing(8)
        self.pause_button = QPushButton("&Pausar")
        self.pause_button.setObjectName("pauseDownloads")
        self.pause_button.setIcon(themed_icon("ri.pause-line"))
        self.resume_button = QPushButton("&Retomar")
        self.resume_button.setObjectName("resumeDownloads")
        self.resume_button.setIcon(themed_icon("ri.play-line"))
        self.cancel_job_button = QPushButton("Cancelar &item")
        self.cancel_job_button.setObjectName("cancelDownloadItem")
        self.cancel_job_button.setProperty("danger", True)
        self.cancel_job_button.setIcon(themed_icon("ri.close-line", on_danger=True))
        self.cancel_task_button = QPushButton("Cancelar &artefato")
        self.cancel_task_button.setObjectName("cancelDownloadArtifact")
        self.cancel_task_button.setProperty("danger", True)
        self.cancel_task_button.setIcon(themed_icon("ri.close-circle-line", on_danger=True))
        self.retry_button = QPushButton("&Tentar novamente")
        self.retry_button.setObjectName("retryDownload")
        self.retry_button.setIcon(themed_icon("ri.restart-line"))
        self.cancel_all_button = QPushButton("Cancelar &todos")
        self.cancel_all_button.setObjectName("cancelAllDownloads")
        self.cancel_all_button.setProperty("danger", True)
        self.cancel_all_button.setIcon(themed_icon("ri.stop-circle-line", on_danger=True))
        self.refresh_button = QPushButton("At&ualizar")
        self.refresh_button.setObjectName("refreshDownloads")
        self.refresh_button.setIcon(themed_icon("ri.refresh-line"))
        for index, button in enumerate(
            (
                self.pause_button,
                self.resume_button,
                self.cancel_job_button,
                self.cancel_task_button,
                self.retry_button,
                self.cancel_all_button,
                self.refresh_button,
            )
        ):
            controls.addWidget(button, index // 4, index % 4)
        controls.setColumnStretch(3, 1)
        layout.addLayout(controls)

        self.queue_list = QListView()
        self.queue_list.setObjectName("queueList")
        self.queue_list.setAccessibleName("Lista de downloads")
        self.queue_list.setAccessibleDescription(
            "Cartões com estado, ação atual, progresso, tamanho, velocidade e erros."
        )
        self.queue_list.setModel(self.filter_model)
        self.queue_list.setItemDelegate(_DownloadCardDelegate(self.queue_list))
        self.queue_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.queue_list.setResizeMode(QListView.ResizeMode.Adjust)
        self.queue_list.setSpacing(2)
        self.queue_list.setUniformItemSizes(True)

        self.empty_state = QFrame()
        self.empty_state.setObjectName("downloadsEmptyState")
        empty_layout = QVBoxLayout(self.empty_state)
        empty_layout.addStretch(1)
        self.empty_title = QLabel("Nenhum download ainda")
        self.empty_title.setObjectName("downloadsEmptyTitle")
        self.empty_title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.empty_detail = QLabel(
            "Os itens adicionados em Produção aparecerão aqui para acompanhamento."
        )
        self.empty_detail.setWordWrap(True)
        self.empty_detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        empty_layout.addWidget(self.empty_title)
        empty_layout.addWidget(self.empty_detail)
        empty_layout.addStretch(1)

        self.results_stack = QStackedWidget()
        self.results_stack.setObjectName("downloadsResults")
        self.results_stack.addWidget(self.queue_list)
        self.results_stack.addWidget(self.empty_state)
        layout.addWidget(self.results_stack, 1)

        log_body = QWidget()
        log_layout = QVBoxLayout(log_body)
        log_layout.setContentsMargins(0, 0, 0, 0)
        self.log_text = QPlainTextEdit()
        self.log_text.setObjectName("queueErrorLog")
        self.log_text.setReadOnly(True)
        self.log_text.setAccessibleName("Log do item selecionado")
        self.log_text.setPlaceholderText(
            "Selecione, na lista acima, um item com erro para ver o log completo."
        )
        self.log_text.setMinimumHeight(140)
        log_download_row = QHBoxLayout()
        self.log_download_button = QPushButton("Baixar log completo")
        self.log_download_button.setObjectName("downloadErrorLog")
        self.log_download_button.setIcon(themed_icon("ri.download-2-line"))
        self.log_download_button.setEnabled(False)
        log_download_row.addWidget(self.log_download_button)
        log_download_row.addStretch(1)
        log_layout.addWidget(self.log_text)
        log_layout.addLayout(log_download_row)
        self.log_section = CollapsibleSection("Log do item selecionado", log_body)
        self.log_section.setObjectName("queueLogSection")
        self._log_text_full = ""
        layout.addWidget(self.log_section)

        self.recovery_group = QGroupBox("Recuperação após interrupção")
        recovery_layout = QVBoxLayout(self.recovery_group)
        recovery_layout.addWidget(
            QLabel(
                "Escolha uma ação para cada artefato interrompido. Retomar só é "
                "habilitado quando a operação realmente suporta continuação."
            )
        )
        self.recovery_table = QTableView()
        self.recovery_table.setObjectName("queueRecoveryTable")
        self.recovery_table.setModel(self.recovery_model)
        self.recovery_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.recovery_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.recovery_table.verticalHeader().setVisible(False)
        self.recovery_table.horizontalHeader().setStretchLastSection(True)
        recovery_layout.addWidget(self.recovery_table)
        recovery_actions = QHBoxLayout()
        self.recovery_resume_button = QPushButton("Retomar")
        self.recovery_resume_button.setIcon(themed_icon("ri.play-line"))
        self.recovery_restart_button = QPushButton("Reiniciar")
        self.recovery_restart_button.setIcon(themed_icon("ri.restart-line"))
        self.recovery_cancel_button = QPushButton("Cancelar")
        self.recovery_cancel_button.setIcon(themed_icon("ri.close-line"))
        recovery_actions.addWidget(self.recovery_resume_button)
        recovery_actions.addWidget(self.recovery_restart_button)
        recovery_actions.addWidget(self.recovery_cancel_button)
        recovery_actions.addStretch(1)
        recovery_layout.addLayout(recovery_actions)
        self.recovery_group.hide()
        layout.addWidget(self.recovery_group)

        self.status_label = QLabel()
        self.status_label.setObjectName("queueStatus")
        self.status_label.setWordWrap(True)
        self.status_label.setAccessibleName("Status dos downloads")
        self.status_label.setText("Carregando downloads…")
        layout.addWidget(self.status_label)

        self.pause_button.clicked.connect(self._pause)
        self.resume_button.clicked.connect(self._resume)
        self.cancel_job_button.clicked.connect(self._cancel_job)
        self.cancel_task_button.clicked.connect(self._cancel_task)
        self.retry_button.clicked.connect(self._manual_retry)
        self.cancel_all_button.clicked.connect(self._confirm_cancel_all)
        self.refresh_button.clicked.connect(self.refresh)
        self.search_edit.textChanged.connect(self._apply_filters)
        self.state_filter.currentIndexChanged.connect(self._apply_filters)
        self.artifact_filter.currentIndexChanged.connect(self._apply_filters)
        find_shortcut = QShortcut(QKeySequence.StandardKey.Find, self)
        find_shortcut.activated.connect(self.search_edit.setFocus)
        clear_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self.search_edit)
        clear_shortcut.activated.connect(self.search_edit.clear)
        self.recovery_resume_button.clicked.connect(
            lambda: self._resolve_recovery(RecoveryAction.RESUME)
        )
        self.recovery_restart_button.clicked.connect(
            lambda: self._resolve_recovery(RecoveryAction.RESTART)
        )
        self.recovery_cancel_button.clicked.connect(
            lambda: self._resolve_recovery(RecoveryAction.CANCEL)
        )
        self.log_download_button.clicked.connect(self._download_log)
        self._update_controls()

    @Slot()
    def refresh(self) -> None:
        if not self.model.request_in_flight:
            self.model.refresh()
        self._request_recovery()

    @Slot()
    def _periodic_refresh(self) -> None:
        if not self.model.request_in_flight:
            self.model.refresh_head()
        self._request_recovery()

    def stop_refresh(self) -> None:
        self._refresh_timer.stop()
        self.model.clear()
        self.filter_model.stop_scan()
        self._recovery_generation += 1
        self._action_generation += 1

    @Slot(object)
    def _page_applied(self, value: object) -> None:
        if not isinstance(value, QueuePageSnapshot):
            return
        self._paused = value.paused
        self._set_counters(value.counters)
        self._sync_results_state()
        self._update_controls()
        self.state_changed.emit()

    def _request_recovery(self) -> None:
        if self._recovery_in_flight:
            return
        self._recovery_generation += 1
        generation = self._recovery_generation
        self._recovery_in_flight = True

        def completed(snapshot: RecoverySnapshot) -> None:
            with suppress(RuntimeError):
                self._bridge.recovery_arrived.emit(snapshot)

        def failed(callback_generation: int, message: str) -> None:
            with suppress(RuntimeError):
                self._bridge.recovery_failed.emit(callback_generation, message)

        try:
            self._facade.request_recovery(
                generation=generation,
                completed=completed,
                failed=failed,
            )
        except Exception as exc:
            self._recovery_in_flight = False
            self._show_error(str(exc) or "Falha ao consultar a recuperação.")

    @Slot(object)
    def _recovery_arrived(self, value: object) -> None:
        if not isinstance(value, RecoverySnapshot) or value.generation != self._recovery_generation:
            return
        self._recovery_in_flight = False
        previous = self._selected_recovery_row()
        self.recovery_model.set_rows(value.rows)
        self.recovery_group.setVisible(bool(value.rows))
        if previous is not None and self._selected_recovery_row() is None:
            self._reselect_recovery_task(previous.task_id)
        self._update_controls()

    def _reselect_recovery_task(self, task_id: str) -> None:
        for row in range(self.recovery_model.rowCount()):
            snapshot = self.recovery_model.row_snapshot(row)
            if snapshot is not None and snapshot.task_id == task_id:
                self.recovery_table.selectRow(row)
                return

    @Slot(int, str)
    def _recovery_failed(self, generation: int, message: str) -> None:
        if generation != self._recovery_generation:
            return
        self._recovery_in_flight = False
        self._show_error(message)

    def select_task_row(self, row: int) -> None:
        """Select a card by its row in the visible (filtered) list."""

        index = self.filter_model.index(row, 0)
        if not index.isValid():
            return
        self.queue_list.selectionModel().select(
            index, QItemSelectionModel.SelectionFlag.ClearAndSelect
        )
        self.queue_list.setCurrentIndex(index)

    def _selected_queue_row(self) -> QueueRowSnapshot | None:
        indexes = self.queue_list.selectionModel().selectedIndexes()
        if not indexes:
            return None
        source_index = self.filter_model.mapToSource(indexes[0])
        return self.model.row_snapshot(source_index.row())

    def _selected_recovery_row(self) -> RecoveryRowSnapshot | None:
        indexes = self.recovery_table.selectionModel().selectedRows()
        return self.recovery_model.row_snapshot(indexes[0].row()) if indexes else None

    @Slot()
    def _selection_changed(self) -> None:
        self._update_controls()

    @Slot()
    def _apply_filters(self) -> None:
        states = cast(frozenset[ArtifactTaskState] | None, self.state_filter.currentData())
        artifact = cast(ArtifactKind | None, self.artifact_filter.currentData())
        self.filter_model.set_filters(
            search=self.search_edit.text(),
            states=states,
            artifact=artifact,
        )

    @Slot()
    def _filter_changed(self) -> None:
        self.queue_list.clearSelection()
        self._sync_results_state()
        self._update_controls()

    @Slot()
    def _sync_results_state(self) -> None:
        total = self.model.total_rows
        visible = self.filter_model.rowCount()
        loaded = self.model.rowCount()
        empty = total == 0 or (self.filter_model.filter_active and visible == 0)
        self.results_stack.setCurrentWidget(self.empty_state if empty else self.queue_list)
        if total == 0:
            self.empty_title.setText("Nenhum download ainda")
            self.empty_detail.setText(
                "Os itens adicionados em Resultados aparecerão aqui para acompanhamento."
            )
            self.status_label.setText("Fila vazia.")
        elif self.filter_model.filter_active and visible == 0:
            self.empty_title.setText("Nenhum download encontrado")
            self.empty_detail.setText("Ajuste a busca ou os filtros para ver outros downloads.")
            if self.model.canFetchMore():
                self.status_label.setText(f"Procurando em {loaded} de {total} downloads…")
            else:
                self.status_label.setText(f"Nenhum resultado em {total} downloads.")
        elif self.filter_model.filter_active:
            suffix = " · busca em andamento" if self.model.canFetchMore() else ""
            self.status_label.setText(
                f"{visible} resultado(s) em {loaded} de {total or loaded} downloads{suffix}."
            )
        elif total is not None:
            self.status_label.setText(f"Exibindo {loaded} de {total} downloads.")

    @Slot()
    def _recovery_selection_changed(self) -> None:
        self._update_controls()

    @Slot()
    def _pause(self) -> None:
        self._start_action(self._facade.pause_queue)

    @Slot()
    def _resume(self) -> None:
        self._start_action(self._facade.resume_queue)

    @Slot()
    def _cancel_job(self) -> None:
        row = self._selected_queue_row()
        if row is not None:
            self._start_action(self._facade.cancel_job, row.job_id)

    @Slot()
    def _cancel_task(self) -> None:
        row = self._selected_queue_row()
        if row is not None:
            self._start_action(self._facade.cancel_task, row.task_id)

    @Slot()
    def _manual_retry(self) -> None:
        row = self._selected_queue_row()
        if row is not None:
            self._start_action(self._facade.manual_retry, row.task_id)

    @Slot()
    def _confirm_cancel_all(self) -> None:
        answer = QMessageBox.question(
            self,
            "Cancelar fila",
            "Cancelar todos os Jobs pendentes e solicitar o cancelamento "
            "dos que estão em execução?",
            QMessageBox.StandardButton.Cancel | QMessageBox.StandardButton.Yes,
            QMessageBox.StandardButton.Cancel,
        )
        if answer is QMessageBox.StandardButton.Yes:
            self._start_action(self._facade.cancel_all)

    def _resolve_recovery(self, action: RecoveryAction) -> None:
        row = self._selected_recovery_row()
        if row is None or (action is RecoveryAction.RESUME and not row.resumable):
            return
        self._start_action(self._facade.resolve_recovery, row.task_id, action)

    def _start_action(self, operation: Callable[..., None], *args: object) -> None:
        if self._action_pending:
            return
        self._action_generation += 1
        generation = self._action_generation
        self._action_pending = True
        self.status_label.setText("Aplicando ação…")
        self._update_controls()

        def completed(callback_generation: int, message: str | None) -> None:
            with suppress(RuntimeError):
                self._bridge.action_finished.emit(callback_generation, message)

        def failed(callback_generation: int, message: str) -> None:
            with suppress(RuntimeError):
                self._bridge.operation_failed.emit(callback_generation, message)

        try:
            operation(
                *args,
                generation=generation,
                completed=completed,
                failed=failed,
            )
        except Exception as exc:
            self._action_pending = False
            self._show_error(str(exc) or "Falha ao solicitar a ação.")
            self._update_controls()

    @Slot(int, object)
    def _action_finished(self, generation: int, value: object) -> None:
        if generation != self._action_generation:
            return
        self._action_pending = False
        message = cast(str | None, value)
        self.status_label.setText(message or "Ação concluída.")
        self.action_completed.emit(message or "Ação concluída.")
        self._update_controls()
        self.refresh()

    @Slot(int, str)
    def _operation_failed(self, generation: int, message: str) -> None:
        if generation not in {self._action_generation, self._recovery_generation}:
            return
        if generation == self._action_generation:
            self._action_pending = False
        self._show_error(message)
        self._update_controls()

    @Slot(str)
    def _show_error(self, message: str) -> None:
        self.status_label.setText(message or "Falha ao atualizar a fila.")

    def _set_counters(self, counters: QueueCountersSnapshot) -> None:
        self._counters = counters
        self.pending_label.setText(f"Pendentes: {counters.pending}")
        self.running_label.setText(f"Em execução: {counters.running}")
        self.completed_label.setText(f"Concluídos: {counters.completed}")
        self.failed_label.setText(f"Falharam: {counters.failed}")
        self.cancelled_label.setText(f"Cancelados: {counters.cancelled}")

    def _update_controls(self) -> None:
        selected = self._selected_queue_row() if hasattr(self, "queue_list") else None
        recovery = self._selected_recovery_row() if hasattr(self, "recovery_table") else None
        enabled = not self._action_pending
        active_count = self._counters.pending + self._counters.running
        cancellable = selected is not None and selected.state in {
            ArtifactTaskState.PENDING,
            ArtifactTaskState.READY,
            ArtifactTaskState.RUNNING,
            ArtifactTaskState.RETRY_WAIT,
            ArtifactTaskState.PAUSED,
            ArtifactTaskState.INTERRUPTED,
        }
        self.pause_button.setEnabled(enabled and not self._paused and active_count > 0)
        self.resume_button.setEnabled(enabled and self._paused and active_count > 0)
        self.cancel_job_button.setEnabled(enabled and cancellable)
        self.cancel_task_button.setEnabled(enabled and cancellable)
        self.retry_button.setEnabled(
            enabled and selected is not None and selected.state is ArtifactTaskState.FAILED
        )
        self.cancel_all_button.setEnabled(enabled and active_count > 0)
        self.refresh_button.setEnabled(enabled)
        self.recovery_resume_button.setEnabled(
            enabled and recovery is not None and recovery.resumable
        )
        self.recovery_restart_button.setEnabled(enabled and recovery is not None)
        self.recovery_cancel_button.setEnabled(enabled and recovery is not None)
        self._update_log_section(selected)

    def _update_log_section(self, selected: QueueRowSnapshot | None) -> None:
        if selected is None or not selected.short_error:
            self._log_text_full = ""
            self.log_text.clear()
            self.log_download_button.setEnabled(False)
            return
        lines = [
            f"Item: {selected.item}",
            f"Artefato: {artifact_label(selected.artifact)}",
            f"Estado: {state_label(selected.state)}",
            f"Tentativa: {selected.attempt}/{selected.max_attempts}",
            "",
            selected.short_error,
        ]
        if selected.technical_detail:
            lines += ["", f"Detalhe técnico: {selected.technical_detail}"]
        text = "\n".join(lines)
        if text != self._log_text_full:
            self._log_text_full = text
            self.log_text.setPlainText(text)
            self.log_section.set_expanded(True)
        self.log_download_button.setEnabled(True)

    @Slot()
    def _download_log(self) -> None:
        if not self._log_text_full:
            return
        path, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "Salvar log completo",
            "noxflow-log.txt",
            "Arquivo de texto (*.txt)",
        )
        if not path:
            return
        try:
            # utf-8-sig writes a BOM so Notepad and other Windows text editors
            # reliably detect UTF-8 instead of guessing the system codepage
            # and mangling accented characters (the mojibake this fixes).
            with open(path, "w", encoding="utf-8-sig") as handle:
                handle.write(self._log_text_full)
        except OSError as exc:
            self.status_label.setText(f"Não foi possível salvar o log: {exc}")

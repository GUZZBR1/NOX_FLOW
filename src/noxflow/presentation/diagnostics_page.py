"""Embedded, asynchronous diagnostics page with bounded safe log preview."""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import suppress

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from noxflow.domain.diagnostics import DiagnosticReport
from noxflow.domain.enums import DiagnosticStatus
from noxflow.presentation.theme import icon as themed_icon

_LOGGER = logging.getLogger(__name__)


class _DiagnosticPageWorker(QObject):
    completed = Signal(object)
    failed = Signal()
    finished = Signal()

    def __init__(self, operation: Callable[[], DiagnosticReport]) -> None:
        super().__init__()
        self._operation = operation

    @Slot()
    def run(self) -> None:
        try:
            self.completed.emit(self._operation())
        except Exception:
            _LOGGER.exception("Falha inesperada durante o diagnóstico")
            self.failed.emit()
        finally:
            self.finished.emit()


class DiagnosticsPage(QWidget):
    shutdown_completed = Signal()
    diagnostic_completed = Signal(object)

    def __init__(
        self,
        operation: Callable[[], DiagnosticReport],
        cancel: Callable[[], None],
        *,
        prepare: Callable[[], None] = lambda: None,
        recent_logs: Callable[[], str] = lambda: "Nenhum log recente disponível.",
        open_logs: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("diagnosticsPage")
        self._operation = operation
        self._cancel = cancel
        self._prepare = prepare
        self._recent_logs = recent_logs
        self._open_logs = open_logs
        self._report: DiagnosticReport | None = None
        self._thread: QThread | None = None
        self._worker: _DiagnosticPageWorker | None = None
        self._external_busy = False

        self.status_label = QLabel("Execute a verificação do ambiente.")
        self.status_label.setObjectName("diagnosticsStatus")
        self.summary = QPlainTextEdit()
        self.summary.setObjectName("diagnosticsSummary")
        self.summary.setAccessibleName("Resumo do diagnóstico")
        self.summary.setReadOnly(True)
        self.summary.setPlaceholderText(
            "Versões, dependências, banco, diretórios e espaço livre aparecerão aqui."
        )
        self.logs = QPlainTextEdit()
        self.logs.setObjectName("diagnosticsRecentLogs")
        self.logs.setAccessibleName("Resumo dos logs recentes")
        self.logs.setReadOnly(True)
        self.logs.setPlaceholderText("Use “Resumo dos logs” para carregar apenas o trecho recente.")

        self.run_button = QPushButton("Executar diagnóstico")
        self.run_button.setObjectName("runDiagnosticsPage")
        self.run_button.setProperty("primary", True)
        self.run_button.setIcon(themed_icon("ri.stethoscope-line", on_accent=True))
        self.copy_button = QPushButton("Copiar diagnóstico")
        self.copy_button.setObjectName("copyDiagnosticsPage")
        self.copy_button.setIcon(themed_icon("ri.file-copy-line"))
        self.copy_button.setEnabled(False)
        self.logs_button = QPushButton("Resumo dos logs")
        self.logs_button.setObjectName("recentDiagnosticsLogs")
        self.logs_button.setIcon(themed_icon("ri.file-list-3-line"))
        self.open_logs_button = QPushButton("Abrir pasta de logs")
        self.open_logs_button.setObjectName("openDiagnosticsLogs")
        self.open_logs_button.setIcon(themed_icon("ri.folder-open-line"))
        self.open_logs_button.setEnabled(open_logs is not None)

        buttons = QHBoxLayout()
        for button in (
            self.run_button,
            self.copy_button,
            self.logs_button,
            self.open_logs_button,
        ):
            buttons.addWidget(button)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.status_label)
        layout.addWidget(self.summary, 2)
        layout.addWidget(QLabel("Logs recentes (conteúdo limitado e sanitizado)"))
        layout.addWidget(self.logs, 1)
        layout.addLayout(buttons)

        self.run_button.clicked.connect(self.start)
        self.copy_button.clicked.connect(self.copy_summary)
        self.logs_button.clicked.connect(self.show_recent_logs)
        self.open_logs_button.clicked.connect(self.open_logs_directory)

    @property
    def running(self) -> bool:
        return self._thread is not None

    @Slot()
    def start(self) -> None:
        if self._external_busy or (self._thread is not None and self._thread.isRunning()):
            return
        self._prepare()
        self.run_button.setEnabled(False)
        self.copy_button.setEnabled(False)
        self.status_label.setText("Verificando o ambiente…")
        thread = QThread(self)
        worker = _DiagnosticPageWorker(self._operation)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.completed.connect(self._show_report)
        worker.failed.connect(self._show_error)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._thread_finished)
        self._thread = thread
        self._worker = worker
        thread.start()

    @Slot(object)
    def _show_report(self, value: object) -> None:
        if not isinstance(value, DiagnosticReport):
            self._show_error()
            return
        self._report = value
        label, semantic = {
            DiagnosticStatus.APPROVED: ("Tudo certo", "success"),
            DiagnosticStatus.WARNING: ("Atenção necessária", "warning"),
            DiagnosticStatus.ERROR: ("Erro encontrado", "error"),
        }[value.status]
        self.status_label.setText(f"Estado geral: {label}")
        self._set_status_semantic(semantic)
        self.summary.setPlainText(value.sanitized_summary())
        self.copy_button.setEnabled(True)
        self.diagnostic_completed.emit(value)

    @Slot()
    def _show_error(self) -> None:
        self.status_label.setText("Não foi possível concluir o diagnóstico.")
        self._set_status_semantic("error")
        self.summary.setPlainText("Tente novamente ou consulte o resumo dos logs.")

    def _set_status_semantic(self, semantic: str) -> None:
        self.status_label.setProperty("semantic", semantic)
        style = self.status_label.style()
        if style is not None:
            style.unpolish(self.status_label)
            style.polish(self.status_label)

    @Slot()
    def _thread_finished(self) -> None:
        thread = self._thread
        self._thread = None
        self._worker = None
        self.run_button.setEnabled(True)
        if thread is not None:
            thread.deleteLater()
        self.shutdown_completed.emit()

    @Slot()
    def copy_summary(self) -> None:
        if self._report is not None:
            QApplication.clipboard().setText(self._report.sanitized_summary())

    @Slot()
    def show_recent_logs(self) -> None:
        try:
            self.logs.setPlainText(self._recent_logs())
        except Exception:
            _LOGGER.exception("Falha ao obter resumo dos logs")
            self.logs.setPlainText("Não foi possível obter o resumo dos logs.")

    @Slot()
    def open_logs_directory(self) -> None:
        if self._open_logs is None:
            return
        try:
            self._open_logs()
        except Exception:
            _LOGGER.exception("Falha ao abrir a pasta de logs")
            self.status_label.setText("Não foi possível abrir a pasta de logs.")

    def shutdown(self, timeout_ms: int = 6_000) -> bool:
        del timeout_ms
        thread = self._thread
        if thread is None or not thread.isRunning():
            return True
        worker = self._worker
        if worker is not None:
            with suppress(RuntimeError):
                worker.completed.disconnect(self._show_report)
            with suppress(RuntimeError):
                worker.failed.disconnect(self._show_error)
        self._cancel()
        thread.requestInterruption()
        thread.quit()
        return False

    def set_external_busy(self, busy: bool) -> None:
        self._external_busy = busy
        if self._thread is None:
            self.run_button.setEnabled(not busy)

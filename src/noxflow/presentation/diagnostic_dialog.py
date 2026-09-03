from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import suppress

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent, QShowEvent
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from noxflow.domain.diagnostics import DiagnosticReport
from noxflow.presentation.theme import icon as themed_icon

_LOGGER = logging.getLogger(__name__)


class DiagnosticWorker(QObject):
    completed = Signal(object)
    failed = Signal(str)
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
            self.failed.emit("Não foi possível concluir o diagnóstico.")
        finally:
            self.finished.emit()


class DiagnosticDialog(QDialog):
    diagnostic_completed = Signal(object)

    def __init__(
        self,
        operation: Callable[[], DiagnosticReport],
        cancel: Callable[[], None],
        prepare: Callable[[], None] = lambda: None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._operation = operation
        self._cancel = cancel
        self._prepare = prepare
        self._thread: QThread | None = None
        self._worker: DiagnosticWorker | None = None
        self._report: DiagnosticReport | None = None
        self._close_after_shutdown = False
        self.setWindowTitle("Diagnóstico do NoxFlow")
        self.resize(660, 500)

        self.status_label = QLabel("Pronto para verificar o ambiente.")
        self.status_label.setObjectName("diagnosticStatus")
        self.output = QPlainTextEdit()
        self.output.setReadOnly(True)
        self.output.setObjectName("diagnosticOutput")
        self.run_button = QPushButton("Executar diagnóstico")
        self.run_button.setObjectName("runDiagnostic")
        self.run_button.setIcon(themed_icon("ri.stethoscope-line"))
        self.run_button.setDefault(True)
        self.run_button.setFocus()
        self.copy_button = QPushButton("Copiar resumo")
        self.copy_button.setObjectName("copyDiagnostic")
        self.copy_button.setIcon(themed_icon("ri.file-copy-line"))
        self.copy_button.setEnabled(False)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        buttons.rejected.connect(self.close)
        self.run_button.clicked.connect(self.start_diagnostic)
        self.copy_button.clicked.connect(self.copy_summary)

        layout = QVBoxLayout(self)
        layout.addWidget(self.status_label)
        layout.addWidget(self.output)
        layout.addWidget(self.run_button)
        layout.addWidget(self.copy_button)
        layout.addWidget(buttons)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        parent = self.parentWidget()
        available = (
            parent.size() if parent is not None else self.screen().availableGeometry().size()
        )
        margin = 32
        self.resize(
            min(660, max(320, available.width() - margin)),
            min(500, max(240, available.height() - margin)),
        )

    @Slot()
    def start_diagnostic(self) -> None:
        if self._thread is not None and self._thread.isRunning():
            return
        self.run_button.setEnabled(False)
        self.copy_button.setEnabled(False)
        self.status_label.setText("Verificando o ambiente…")
        self.output.setPlainText("O diagnóstico está em execução.")
        self._prepare()
        thread = QThread(self)
        worker = DiagnosticWorker(self._operation)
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
    def _show_report(self, report: object) -> None:
        if not isinstance(report, DiagnosticReport):
            self._show_error("O diagnóstico retornou um resultado inválido.")
            return
        self._report = report
        self.status_label.setText(f"Estado geral: {report.status.value}")
        self.output.setPlainText(report.sanitized_summary())
        self.copy_button.setEnabled(True)
        self.diagnostic_completed.emit(report)

    @Slot(str)
    def _show_error(self, message: str) -> None:
        self.status_label.setText("Falha no diagnóstico")
        self.output.setPlainText(message)

    @Slot()
    def _thread_finished(self) -> None:
        self.run_button.setEnabled(True)
        thread = self._thread
        self._thread = None
        self._worker = None
        if thread is not None:
            thread.deleteLater()
        if self._close_after_shutdown:
            self._close_after_shutdown = False
            QTimer.singleShot(0, self.close)

    @Slot()
    def copy_summary(self) -> None:
        if self._report is not None:
            QApplication.clipboard().setText(self._report.sanitized_summary())

    def closeEvent(self, event: QCloseEvent) -> None:
        thread = self._thread
        if thread is not None and thread.isRunning():
            worker = self._worker
            if worker is not None:
                with suppress(RuntimeError):
                    worker.completed.disconnect(self._show_report)
                with suppress(RuntimeError):
                    worker.failed.disconnect(self._show_error)
            self._cancel()
            thread.requestInterruption()
            thread.quit()
            self._close_after_shutdown = True
            event.ignore()
            return
        event.accept()
        super().closeEvent(event)

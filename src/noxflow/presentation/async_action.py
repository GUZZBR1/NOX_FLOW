"""Reusable one-shot worker for potentially blocking presentation actions."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future

from PySide6.QtCore import QObject, QThread, Signal, Slot


class _ActionWorker(QObject):
    completed = Signal(object)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, operation: Callable[[], object]) -> None:
        super().__init__()
        self._operation = operation

    @Slot()
    def run(self) -> None:
        try:
            value = self._operation()
            if isinstance(value, Future):
                value = value.result()
            self.completed.emit(value)
        except Exception as error:
            self.failed.emit(str(error) or "A operação não pôde ser concluída.")
        finally:
            self.finished.emit()


class AsyncAction(QObject):
    """Execute a callable (and any returned Future) away from the GUI thread."""

    completed = Signal(object)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._thread: QThread | None = None
        self._worker: _ActionWorker | None = None

    @property
    def running(self) -> bool:
        return self._thread is not None

    def start(self, operation: Callable[[], object]) -> bool:
        if self._thread is not None:
            return False
        thread = QThread(self)
        worker = _ActionWorker(operation)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.completed.connect(self.completed)
        worker.failed.connect(self.failed)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._thread_finished)
        self._thread = thread
        self._worker = worker
        thread.start()
        return True

    @Slot()
    def _thread_finished(self) -> None:
        thread = self._thread
        self._thread = None
        self._worker = None
        if thread is not None:
            thread.deleteLater()
        self.finished.emit()

    def shutdown(self, timeout_ms: int = 8_000) -> bool:
        del timeout_ms
        thread = self._thread
        if thread is None or not thread.isRunning():
            return True
        thread.requestInterruption()
        thread.quit()
        return False

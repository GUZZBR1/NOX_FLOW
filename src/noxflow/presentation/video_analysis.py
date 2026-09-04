from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import suppress

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from noxflow.domain.video import (
    Availability,
    LiveStatus,
    VideoAnalysisError,
    VideoAnalysisErrorCode,
    VideoAnalysisState,
    VideoMetadata,
    VideoUrl,
    VideoUrlError,
)
from noxflow.presentation.collapsible_section import CollapsibleSection
from noxflow.presentation.output_selector import OutputSelector
from noxflow.presentation.theme import icon as themed_icon

_LOG = logging.getLogger(__name__)


class _VideoAnalysisWorker(QObject):
    completed = Signal(object, int)
    failed = Signal(object, int)
    finished = Signal()

    def __init__(
        self, operation: Callable[[str], VideoMetadata], url: str, generation: int
    ) -> None:
        super().__init__()
        self._operation = operation
        self._url = url
        self._generation = generation

    @Slot()
    def run(self) -> None:
        try:
            self.completed.emit(self._operation(self._url), self._generation)
        except VideoAnalysisError as exc:
            if exc.technical_detail:
                _LOG.warning(
                    "Falha externa na análise (%s): %s", exc.code.value, exc.technical_detail
                )
            self.failed.emit(exc, self._generation)
        except Exception:
            _LOG.exception("Falha interna inesperada na análise de vídeo")
            self.failed.emit(
                VideoAnalysisError(
                    code=VideoAnalysisErrorCode.INTERNAL,
                    user_message="Ocorreu uma falha interna durante a análise.",
                ),
                self._generation,
            )
        finally:
            self.finished.emit()


class VideoAnalysisPanel(QWidget):
    state_changed = Signal(object)
    analysis_completed = Signal(object)
    entry_activated = Signal()
    shutdown_completed = Signal()

    def __init__(
        self,
        operation: Callable[[str], VideoMetadata] | None = None,
        cancel: Callable[[], None] | None = None,
        prepare: Callable[[], None] | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("videoAnalysisPanel")
        self._operation = operation
        self._cancel = cancel or (lambda: None)
        self._prepare = prepare or (lambda: None)
        self._flow_dispatch: Callable[[str], bool] | None = None
        self.state = VideoAnalysisState.IDLE
        self._thread: QThread | None = None
        self._worker: _VideoAnalysisWorker | None = None
        self._generation = 0
        self._close_after_shutdown = False
        self.output_selector: OutputSelector | None = None

        self.url_input = QLineEdit()
        self.url_input.setObjectName("videoUrl")
        self.url_input.setAccessibleName("URL do vídeo")
        self.url_input.setPlaceholderText("https://www.youtube.com/watch?v=…")
        self.analyze_button = QPushButton()
        self.analyze_button.setObjectName("analyzeVideo")
        self.analyze_button.setAccessibleName("Analisar vídeo")
        self.analyze_button.setToolTip("Analisar vídeo")
        self.analyze_button.setProperty("primary", True)
        self.analyze_button.setIcon(themed_icon("ri.search-line", on_accent=True))
        self.analyze_button.setFixedWidth(44)
        self.cancel_button = QPushButton("Cancelar")
        self.cancel_button.setObjectName("cancelAnalysis")
        self.cancel_button.setAccessibleName("Cancelar análise do vídeo")
        self.cancel_button.setProperty("danger", True)
        self.cancel_button.setIcon(themed_icon("ri.close-line", on_danger=True))
        self.clear_button = QPushButton("Nova análise")
        self.clear_button.setObjectName("clearAnalysis")
        self.clear_button.setAccessibleName("Iniciar nova análise")
        self.clear_button.setIcon(themed_icon("ri.refresh-line"))
        self.status_label = QLabel("Informe a URL de um vídeo individual.")
        self.status_label.setObjectName("analysisStatus")
        self.status_label.setProperty("role", "muted")
        self.status_label.setWordWrap(True)
        self.status_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.progress = QProgressBar()
        self.progress.setObjectName("analysisProgress")
        self.progress.setRange(0, 0)
        self.result = QPlainTextEdit()
        self.result.setObjectName("analysisResult")
        self.result.setReadOnly(True)
        self.result.setAccessibleName("Metadados do vídeo analisado")
        self.result.setPlaceholderText("Os metadados aparecerão aqui.")
        self.metadata_section = CollapsibleSection("Metadados do vídeo", self.result)
        self.metadata_section.setObjectName("analysisMetadataSection")

        entry_row = QHBoxLayout()
        entry_row.setSpacing(8)
        entry_row.addWidget(self.url_input, 1)
        entry_row.addWidget(self.analyze_button)
        form = QFormLayout()
        form.addRow("URL do vídeo", entry_row)

        actions_row = QHBoxLayout()
        actions_row.setSpacing(8)
        actions_row.addWidget(self.cancel_button, 1)
        actions_row.addWidget(self.clear_button, 1)

        self._body_layout = QVBoxLayout(self)
        self._body_layout.setSpacing(12)
        self._body_layout.addLayout(form)
        self._body_layout.addLayout(actions_row)
        for widget in (
            self.status_label,
            self.progress,
            self.metadata_section,
        ):
            self._body_layout.addWidget(widget)
        # Nothing below this point should stretch to absorb the tab page's
        # leftover height (see CollapsibleSection/OutputSelector's own fixed
        # vertical size policy) — this stretch is what should collect it.
        self._body_layout.addStretch(1)

        self.analyze_button.clicked.connect(self.start_analysis)
        self.cancel_button.clicked.connect(self.cancel_analysis)
        self.clear_button.clicked.connect(self.clear)
        self.url_input.returnPressed.connect(self.start_analysis)
        self.url_input.textChanged.connect(self._notify_entry_activated)
        self._apply_state(VideoAnalysisState.IDLE)

    @Slot(str)
    def _notify_entry_activated(self, value: str) -> None:
        if value:
            self.entry_activated.emit()

    @Slot()
    def start_analysis(self) -> None:
        if self._flow_dispatch is not None:
            self._flow_dispatch(self.url_input.text())
            return
        self._start_analysis()

    def _start_analysis(self) -> None:
        if self._is_running() or self._operation is None:
            if self._operation is None:
                self._fail_validation("A análise de vídeo não está disponível.")
            return
        self._apply_state(VideoAnalysisState.VALIDATING)
        self.result.clear()
        try:
            url = VideoUrl.parse(self.url_input.text())
            self._prepare()
        except VideoUrlError as exc:
            self._fail_validation(str(exc))
            return
        except VideoAnalysisError as exc:
            self._fail_validation(exc.user_message)
            return

        self._generation += 1
        generation = self._generation
        thread = QThread(self)
        worker = _VideoAnalysisWorker(self._operation, url.normalized, generation)
        worker.moveToThread(thread)
        thread.setProperty("analysisGeneration", generation)
        thread.started.connect(worker.run)
        worker.completed.connect(self._complete)
        worker.failed.connect(self._fail)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._thread_done)
        self._thread = thread
        self._worker = worker
        self._apply_state(VideoAnalysisState.ANALYZING)
        thread.start()
        self._apply_controls()

    def attach_output_selector(self, selector: OutputSelector) -> None:
        """Embed the unified Legenda/Vídeo/Áudio chooser below the analyzed metadata."""
        self.output_selector = selector
        # Insert before the trailing stretch item so it stays the last real
        # widget, with the stretch continuing to absorb any leftover height.
        self._body_layout.insertWidget(self._body_layout.count() - 1, selector)

    def analyze_url(self, url: str) -> bool:
        if self.is_busy():
            return False
        self.url_input.setText(url)
        self._start_analysis()
        return self.state is VideoAnalysisState.ANALYZING

    def set_flow_dispatch(self, dispatch: Callable[[str], bool]) -> None:
        self._flow_dispatch = dispatch

    def is_busy(self) -> bool:
        return self._is_running()

    @Slot()
    def cancel_analysis(self) -> None:
        if not self._is_running() or self.state is VideoAnalysisState.CANCELLING:
            return
        self._apply_state(VideoAnalysisState.CANCELLING)
        self._cancel()

    @Slot()
    def clear(self) -> None:
        if self._is_running():
            return
        self._generation += 1
        self.url_input.clear()
        self.result.clear()
        self.status_label.setText("Informe a URL de um vídeo individual.")
        self._apply_state(VideoAnalysisState.IDLE)

    def shutdown(self) -> bool:
        thread = self._thread
        if thread is None or not thread.isRunning():
            return True
        self.cancel_analysis()
        self._generation += 1
        worker = self._worker
        if worker is not None:
            with suppress(RuntimeError):
                worker.completed.disconnect(self._complete)
            with suppress(RuntimeError):
                worker.failed.disconnect(self._fail)
        thread.requestInterruption()
        thread.quit()
        return False

    @Slot(object, int)
    def _complete(self, value: object, generation: int) -> None:
        if generation != self._generation or self.state is VideoAnalysisState.CANCELLING:
            return
        if not isinstance(value, VideoMetadata):
            self._fail(
                VideoAnalysisError(
                    VideoAnalysisErrorCode.INVALID_RESPONSE,
                    "A análise retornou dados inválidos.",
                ),
                generation,
            )
            return
        self.result.setPlainText(_format_metadata(value))
        if value.warning:
            self.status_label.setText("Análise concluída com aviso.")
            self._apply_state(VideoAnalysisState.WARNING)
        else:
            self.status_label.setText("Análise concluída.")
            self._apply_state(VideoAnalysisState.COMPLETED)
        self.analysis_completed.emit(value)

    @Slot(object, int)
    def _fail(self, error: object, generation: int) -> None:
        if generation != self._generation or self.state is VideoAnalysisState.CANCELLING:
            return
        message = (
            error.user_message
            if isinstance(error, VideoAnalysisError)
            else "Não foi possível analisar este vídeo."
        )
        self.result.clear()
        self.status_label.setText(message)
        self._apply_state(VideoAnalysisState.FAILED)

    def _fail_validation(self, message: str) -> None:
        self.result.clear()
        self.status_label.setText(message)
        self._apply_state(VideoAnalysisState.FAILED)

    @Slot()
    def _thread_done(self) -> None:
        sender = self.sender()
        if not isinstance(sender, QThread):
            return
        thread = sender
        generation = thread.property("analysisGeneration")
        thread.deleteLater()
        if self._thread is not thread:
            return
        was_cancelling = (
            self.state is VideoAnalysisState.CANCELLING or generation != self._generation
        )
        self._thread = None
        self._worker = None
        if was_cancelling:
            self.status_label.setText("Análise cancelada.")
            self._apply_state(VideoAnalysisState.CANCELLED)
        else:
            self._apply_controls()
        self.shutdown_completed.emit()
        if self._close_after_shutdown:
            self._close_after_shutdown = False
            QTimer.singleShot(0, self.close)

    def _is_running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.isRunning()

    def _apply_state(self, state: VideoAnalysisState) -> None:
        self.state = state
        if state is VideoAnalysisState.VALIDATING:
            self.status_label.setText("Validando URL…")
        elif state is VideoAnalysisState.ANALYZING:
            self.status_label.setText("Analisando metadados…")
        elif state is VideoAnalysisState.CANCELLING:
            self.status_label.setText("Cancelando análise…")
        self._apply_controls()
        self.state_changed.emit(state)

    def _apply_controls(self) -> None:
        active = self.state in {
            VideoAnalysisState.VALIDATING,
            VideoAnalysisState.ANALYZING,
            VideoAnalysisState.CANCELLING,
        }
        self.url_input.setEnabled(not active)
        self.analyze_button.setEnabled(not active and self._operation is not None)
        self.cancel_button.setEnabled(
            self.state is VideoAnalysisState.ANALYZING and self._is_running()
        )
        self.clear_button.setEnabled(not active)
        self.progress.setVisible(active)

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self.shutdown():
            self._close_after_shutdown = True
            event.ignore()
            return
        event.accept()
        super().closeEvent(event)


def _format_metadata(metadata: VideoMetadata) -> str:
    availability = {
        Availability.UNKNOWN: "desconhecida",
        Availability.PUBLIC: "público",
        Availability.PRIVATE: "privado",
        Availability.UNAVAILABLE: "indisponível",
        Availability.UNLISTED: "não listado",
        Availability.PREMIUM_ONLY: "somente Premium",
        Availability.SUBSCRIBER_ONLY: "somente membros",
        Availability.NEEDS_AUTH: "requer autenticação",
    }[metadata.availability]
    live_status = {
        LiveStatus.NONE: "vídeo comum",
        LiveStatus.IS_LIVE: "ao vivo",
        LiveStatus.UPCOMING: "agendado",
        LiveStatus.COMPLETED: "transmissão encerrada",
    }[metadata.live_status]
    fields = [
        ("Título", metadata.title),
        ("Canal", metadata.channel),
        ("ID do canal", metadata.channel_id),
        ("Duração", metadata.duration_formatted),
        ("Data", metadata.upload_date.isoformat() if metadata.upload_date else None),
        ("Visualizações", f"{metadata.view_count:,}" if metadata.view_count is not None else None),
        ("Disponibilidade", availability),
        ("Transmissão", live_status),
        ("URL", metadata.webpage_url),
        ("Thumbnail remota", metadata.thumbnail_url),
        ("Descrição", metadata.description_summary),
        ("Aviso", metadata.warning),
    ]
    return "\n".join(f"{label}: {value}" for label, value in fields if value is not None)

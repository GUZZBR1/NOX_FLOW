from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from contextlib import suppress
from enum import StrEnum

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent, QShowEvent
from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from noxflow.application.review_intent import ReviewIntent, single_transcript_intent
from noxflow.application.transcripts import BatchTranscriptPolicy
from noxflow.config.models import AppConfig
from noxflow.domain.source import SourceItem
from noxflow.domain.transcript import (
    SubtitleTrack,
    TrackType,
    TranscriptError,
    TranscriptFormat,
    choose_default_track,
)
from noxflow.domain.video import VideoMetadata
from noxflow.presentation.async_action import AsyncAction
from noxflow.presentation.review_dialog import confirm_review
from noxflow.presentation.theme import icon as themed_icon

_LOG = logging.getLogger(__name__)

DiscoverOperation = Callable[[str, str], Sequence[SubtitleTrack]]
SelectedItemsProvider = Callable[[], Sequence[SourceItem]]
EnqueueTranscriptOperation = Callable[[str, str, SubtitleTrack, TranscriptFormat], object]
EnqueueTranscriptBatchOperation = Callable[[Sequence[SourceItem], BatchTranscriptPolicy], object]
EnqueueReviewOperation = Callable[[ReviewIntent], object]


class TranscriptPanelState(StrEnum):
    IDLE = "idle"
    DISCOVERING = "discovering"
    READY = "ready"
    CANCELLING = "cancelling"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class _TranscriptWorker(QObject):
    completed = Signal(object, int, str)
    failed = Signal(object, int)
    finished = Signal()

    def __init__(
        self,
        *,
        kind: str,
        prepare: Callable[[], None],
        discover: DiscoverOperation,
        generation: int,
        video: tuple[str, str] | None = None,
    ) -> None:
        super().__init__()
        self._kind = kind
        self._prepare = prepare
        self._discover = discover
        self._generation = generation
        self._video = video

    @Slot()
    def run(self) -> None:
        try:
            self._prepare()
            assert self._kind == "discover" and self._video is not None
            result = tuple(self._discover(*self._video))
            self.completed.emit(result, self._generation, self._kind)
        except TranscriptError as exc:
            if getattr(exc, "technical_detail", None):
                _LOG.warning("Falha em transcrição: %s", exc.technical_detail)
            self.failed.emit(exc, self._generation)
        except Exception:
            _LOG.exception("Falha interna inesperada no painel de transcrições")
            self.failed.emit(None, self._generation)
        finally:
            self.finished.emit()


class TranscriptPanel(QWidget):
    state_changed = Signal(object)
    discovery_completed = Signal(object)
    shutdown_completed = Signal()

    def __init__(
        self,
        discover: DiscoverOperation | None = None,
        cancel: Callable[[], None] | None = None,
        prepare: Callable[[], None] | None = None,
        selected_items: SelectedItemsProvider | None = None,
        enqueue_transcript: EnqueueTranscriptOperation | None = None,
        enqueue_transcript_batch: EnqueueTranscriptBatchOperation | None = None,
        enqueue_review: EnqueueReviewOperation | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("transcriptPanel")
        self._discover = discover
        self._cancel = cancel or (lambda: None)
        self._prepare = prepare or (lambda: None)
        self._selected_items = selected_items or (lambda: ())
        self._enqueue_transcript = enqueue_transcript
        self._enqueue_transcript_batch = enqueue_transcript_batch
        self._enqueue_review = enqueue_review
        self._video: tuple[str, str] | None = None
        self._pending_video: tuple[str, str] | None = None
        self._tracks: tuple[SubtitleTrack, ...] = ()
        self._thread: QThread | None = None
        self._worker: _TranscriptWorker | None = None
        self._generation = 0
        self._close_after_shutdown = False
        self.state = TranscriptPanelState.IDLE
        self._submission = AsyncAction(self)
        self._submission_expected_count = 1

        self.video_label = QLabel("Nenhum vídeo individual analisado.")
        self.video_label.setObjectName("transcriptVideo")
        self.video_label.setWordWrap(True)
        self.discover_button = QPushButton("Buscar legendas")
        self.discover_button.setObjectName("discoverTranscripts")
        self.discover_button.setAccessibleName("Buscar legendas existentes")
        self.discover_button.setIcon(themed_icon("ri.search-line"))
        self.track_combo = QComboBox()
        self.track_combo.setObjectName("transcriptTrack")
        self.track_combo.setAccessibleName("Idioma e faixa de legenda disponível")
        self.track_combo.setPlaceholderText("Selecionar automaticamente")
        self.format_combo = QComboBox()
        self.format_combo.setObjectName("transcriptFormat")
        self.format_combo.setAccessibleName("Formato da transcrição")
        for label, output_format in _format_options():
            self.format_combo.addItem(label, output_format)
        self.batch_language_input = QLineEdit()
        self.batch_language_input.setObjectName("transcriptBatchLanguage")
        self.batch_language_input.setPlaceholderText("vazio = preferir português; ex.: pt-BR, en")
        self.language_combo = QComboBox()
        self.language_combo.setObjectName("transcriptLanguage")
        self.language_combo.setAccessibleName("Idioma da legenda")
        self.language_combo.addItem("Automático — preferir português", None)
        self.language_combo.addItem("Todos os idiomas disponíveis", "__all__")
        self.batch_track_policy = QComboBox()
        self.batch_track_policy.setObjectName("transcriptBatchTrackPolicy")
        for label, track_policy in _batch_track_options():
            self.batch_track_policy.addItem(label, track_policy)
        self.enqueue_button = QPushButton("Adicionar à fila")
        self.enqueue_button.setObjectName("enqueueTranscript")
        self.enqueue_button.setProperty("primary", True)
        self.enqueue_button.setIcon(themed_icon("ri.add-line", on_accent=True))
        self.cancel_button = QPushButton("Cancelar")
        self.cancel_button.setObjectName("cancelTranscripts")
        self.cancel_button.setIcon(themed_icon("ri.close-line"))
        self.new_button = QPushButton("Nova operação")
        self.new_button.setObjectName("newTranscriptOperation")
        self.new_button.setIcon(themed_icon("ri.refresh-line"))
        self.status_label = QLabel("Analise um vídeo ou selecione itens na origem.")
        self.status_label.setObjectName("transcriptStatus")
        self.status_label.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setObjectName("transcriptProgress")
        self.results = QPlainTextEdit()
        self.results.setObjectName("transcriptResults")
        self.results.setReadOnly(True)
        self.results.setPlaceholderText("Resultados e itens sem legenda aparecerão aqui.")

        form = QFormLayout()
        form.addRow("Vídeo", self.video_label)
        form.addRow("Legenda disponível", self.track_combo)
        form.addRow("Formato", self.format_combo)
        form.addRow("Fonte da legenda", self.batch_track_policy)
        form.addRow("Idioma", self.language_combo)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        for widget in (
            self.discover_button,
            self.enqueue_button,
            self.cancel_button,
            self.new_button,
            self.status_label,
            self.progress,
            self.results,
        ):
            layout.addWidget(widget)

        self.discover_button.clicked.connect(self.start_discovery)
        self.enqueue_button.clicked.connect(self.enqueue_current)
        self.cancel_button.clicked.connect(self.cancel_operation)
        self.new_button.clicked.connect(self.clear_operation)
        self.track_combo.currentIndexChanged.connect(self._apply_controls)
        self.language_combo.currentIndexChanged.connect(self._language_changed)
        self._apply_controls()
        self._submission.completed.connect(self._submission_completed)
        self._submission.failed.connect(self._submission_failed)
        self._submission.finished.connect(self._submission_finished)
        self.batch_language_input.hide()
        self.cancel_button.hide()
        self.results.setMaximumHeight(160)

    @Slot(object)
    def set_video(self, metadata: object) -> None:
        if not isinstance(metadata, VideoMetadata) or self._is_running():
            return
        self.set_video_context(metadata.video_id, metadata.title)

    def set_video_context(self, video_id: str, title: str) -> None:
        if self.is_busy():
            self._pending_video = (video_id, title)
            self.cancel_operation()
            return
        self._apply_video_context(video_id, title)

    def _apply_video_context(self, video_id: str, title: str) -> None:
        self._pending_video = None
        self._generation += 1
        self._video = (video_id, title)
        self._tracks = ()
        self.track_combo.clear()
        self.video_label.setText(f"{title} ({video_id})")
        self.status_label.setText("Vídeo pronto para buscar legendas.")
        self._set_state(TranscriptPanelState.IDLE)

    def apply_defaults(self, config: AppConfig) -> bool:
        if self.is_busy():
            return False
        format_index = self.format_combo.findData(config.default_transcript_format.value)
        if format_index >= 0:
            self.format_combo.setCurrentIndex(format_index)
        self.batch_language_input.setText(config.default_subtitle_language)
        language_index = self.language_combo.findData(config.default_subtitle_language)
        if language_index >= 0:
            self.language_combo.setCurrentIndex(language_index)
        policy = (config.default_subtitle_track_type, config.allow_subtitle_type_fallback)
        policy_index = self.batch_track_policy.findData(policy)
        if policy_index >= 0:
            self.batch_track_policy.setCurrentIndex(policy_index)
        return True

    def refresh_actions(self) -> None:
        self._apply_controls()

    def is_busy(self) -> bool:
        return self._is_running() or self._submission.running

    @Slot()
    def start_discovery(self) -> None:
        if self._is_running() or self._discover is None or self._video is None:
            if self._video is None:
                self._fail_locally("Analise primeiro um vídeo individual.")
            return
        self.results.clear()
        self._start_worker(kind="discover", video=self._video)
        self._set_state(TranscriptPanelState.DISCOVERING)

    def current_subtitle_choice(self) -> tuple[SubtitleTrack, TranscriptFormat] | None:
        """Read the track/format currently chosen for an individual enqueue, if valid."""
        track = self.track_combo.currentData()
        output_format = _selected_format(self.format_combo.currentData())
        if not isinstance(track, SubtitleTrack) or output_format is None:
            return None
        return track, output_format

    def current_batch_policy(self) -> BatchTranscriptPolicy | None:
        """Read the batch policy currently configured for a selection enqueue, if valid."""
        output_format = _selected_format(self.format_combo.currentData())
        track_policy = self.batch_track_policy.currentData()
        if (
            output_format is None
            or not isinstance(track_policy, tuple)
            or len(track_policy) != 2
            or not isinstance(track_policy[0], TrackType)
            or not isinstance(track_policy[1], bool)
        ):
            return None
        language = self.language_combo.currentData()
        language_mode = None
        if language == "__all__":
            from noxflow.application.transcripts import BatchLanguageMode

            language = None
            language_mode = BatchLanguageMode.ALL
        if language_mode is not None:
            return BatchTranscriptPolicy(
                format=output_format,
                language_code=language,
                preferred_track_type=track_policy[0],
                allow_same_language_type_fallback=track_policy[1],
                language_mode=language_mode,
            )
        return BatchTranscriptPolicy(
            format=output_format,
            language_code=language,
            preferred_track_type=track_policy[0],
            allow_same_language_type_fallback=track_policy[1],
        )

    @Slot()
    def enqueue_individual(self) -> None:
        if (
            self._is_busy()
            or self._video is None
            or (self._enqueue_review is None and self._enqueue_transcript is None)
        ):
            return
        track = self.track_combo.currentData()
        output_format = _selected_format(self.format_combo.currentData())
        if not isinstance(track, SubtitleTrack) or output_format is None:
            self._fail_locally("Escolha uma legenda e um formato de saída.")
            return
        video = self._video
        assert video is not None
        if not confirm_review(
            self,
            [
                ("Legenda", self.track_combo.currentText()),
                ("Formato", self.format_combo.currentText()),
            ],
            intro=video[1],
        ):
            return
        self.status_label.setText("Adicionando o Job à fila…")
        self._submission_expected_count = 1

        def submit() -> object:
            if self._enqueue_review is not None:
                return self._enqueue_review(single_transcript_intent(*video, track, output_format))
            assert self._enqueue_transcript is not None
            return self._enqueue_transcript(*video, track, output_format)

        self._submission.start(submit)
        self._apply_controls()

    @Slot()
    def enqueue_current(self) -> None:
        if tuple(self._selected_items()):
            self.enqueue_selected()
        else:
            self.enqueue_individual()

    @Slot()
    def enqueue_selected(self) -> None:
        if self._is_busy() or self._enqueue_transcript_batch is None:
            return
        items = tuple(self._selected_items())
        if not items:
            self._fail_locally("Não há vídeos selecionados na análise de origem.")
            return
        output_format = _selected_format(self.format_combo.currentData())
        track_policy = self.batch_track_policy.currentData()
        if (
            output_format is None
            or not isinstance(track_policy, tuple)
            or len(track_policy) != 2
            or not isinstance(track_policy[0], TrackType)
            or not isinstance(track_policy[1], bool)
        ):
            self._fail_locally("Escolha formato e política de faixa válidos.")
            return
        language = self.language_combo.currentData()
        language_mode = None
        if language == "__all__":
            from noxflow.application.transcripts import BatchLanguageMode

            language = None
            language_mode = BatchLanguageMode.ALL
        self.batch_language_input.setText(language or "")
        policy = (
            BatchTranscriptPolicy(
                format=output_format,
                language_code=language,
                preferred_track_type=track_policy[0],
                allow_same_language_type_fallback=track_policy[1],
                language_mode=language_mode,
            )
            if language_mode is not None
            else BatchTranscriptPolicy(
                format=output_format,
                language_code=language,
                preferred_track_type=track_policy[0],
                allow_same_language_type_fallback=track_policy[1],
            )
        )
        enqueue_batch = self._enqueue_transcript_batch
        assert enqueue_batch is not None
        if not confirm_review(
            self,
            [
                ("Fonte da legenda", self.batch_track_policy.currentText()),
                ("Idioma", self.language_combo.currentText()),
                ("Formato", self.format_combo.currentText()),
            ],
            intro=f"{len(items)} vídeo(s) selecionado(s)",
        ):
            return
        self.status_label.setText(
            f"Adição assíncrona de {len(items)} Job(s) iniciada; acompanhe na aba Fila."
        )
        self._submission_expected_count = len(items)
        self._submission.start(lambda: enqueue_batch(items, policy))
        self._apply_controls()

    @Slot(object)
    def _submission_completed(self, value: object) -> None:
        count = len(value) if isinstance(value, tuple) else self._submission_expected_count
        self.status_label.setText(f"{count} Job(s) persistido(s) e adicionado(s) à fila.")

    @Slot(str)
    def _submission_failed(self, _message: str) -> None:
        _LOG.warning("Falha assíncrona ao adicionar transcrição à fila")
        self._fail_locally(
            "Não foi possível concluir a adição. Alguns Jobs podem ter sido adicionados; "
            "confira Downloads."
        )

    @Slot()
    def _submission_finished(self) -> None:
        self._apply_pending_video()
        self._apply_controls()
        self.shutdown_completed.emit()
        if self._close_after_shutdown:
            self._close_after_shutdown = False
            QTimer.singleShot(0, self.close)

    @Slot()
    def cancel_operation(self) -> None:
        if not self._is_running() or self.state is TranscriptPanelState.CANCELLING:
            return
        self._set_state(TranscriptPanelState.CANCELLING)
        self._cancel()

    @Slot()
    def clear_operation(self) -> None:
        if self._is_running():
            return
        self._generation += 1
        self.results.clear()
        self.status_label.setText("Pronto para uma nova operação.")
        self.progress.setValue(0)
        self._set_state(TranscriptPanelState.READY if self._tracks else TranscriptPanelState.IDLE)

    def shutdown(self) -> bool:
        if not self._submission.shutdown():
            return False
        thread = self._thread
        if thread is None or not thread.isRunning():
            return True
        self.cancel_operation()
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

    def _start_worker(
        self,
        *,
        kind: str,
        video: tuple[str, str] | None = None,
    ) -> None:
        self._generation += 1
        generation = self._generation
        thread = QThread(self)
        worker = _TranscriptWorker(
            kind=kind,
            prepare=self._prepare,
            discover=self._discover or _unavailable_discovery,
            generation=generation,
            video=video,
        )
        worker.moveToThread(thread)
        thread.setProperty("transcriptGeneration", generation)
        thread.started.connect(worker.run)
        worker.completed.connect(self._complete)
        worker.failed.connect(self._fail)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._thread_done)
        self._thread = thread
        self._worker = worker
        thread.start()

    @Slot(object, int, str)
    def _complete(self, value: object, generation: int, kind: str) -> None:
        if generation != self._generation or self.state is TranscriptPanelState.CANCELLING:
            return
        if kind == "discover":
            if not isinstance(value, (tuple, list)):
                self._fail(None, generation)
                return
            tracks = tuple(track for track in value if isinstance(track, SubtitleTrack))
            self._tracks = tracks
            self._show_tracks(tracks)
            self.discovery_completed.emit(tracks)
            if tracks:
                self.status_label.setText(f"{len(tracks)} legenda(s) encontrada(s).")
                self._set_state(TranscriptPanelState.READY)
            else:
                self.status_label.setText("Este vídeo não possui legendas disponíveis.")
                self._set_state(TranscriptPanelState.COMPLETED)
            return

    @Slot(object, int)
    def _fail(self, error: object, generation: int) -> None:
        if generation != self._generation or self.state is TranscriptPanelState.CANCELLING:
            return
        message = (
            error.user_message
            if isinstance(error, TranscriptError)
            else "Ocorreu uma falha interna durante a transcrição."
        )
        self.status_label.setText(message)
        self._set_state(TranscriptPanelState.FAILED)

    def _show_tracks(self, tracks: Sequence[SubtitleTrack]) -> None:
        self.track_combo.clear()
        configured_language = self.batch_language_input.text().strip() or None
        selected_language = configured_language or self.language_combo.currentData()
        self.language_combo.blockSignals(True)
        while self.language_combo.count() > 2:
            self.language_combo.removeItem(2)
        languages: dict[str, str] = {}
        for track in tracks:
            self.track_combo.addItem(_format_track(track), track)
            languages.setdefault(track.language_code, track.language_name)
        for code, name in sorted(languages.items(), key=lambda item: item[1].casefold()):
            self.language_combo.addItem(_format_language(name, code), code)
        if configured_language and configured_language not in languages:
            self.language_combo.addItem(
                f"{configured_language} — preferência configurada; indisponível neste vídeo",
                configured_language,
            )
        index = self.language_combo.findData(selected_language)
        self.language_combo.setCurrentIndex(index if index >= 0 else 0)
        self.language_combo.blockSignals(False)
        default = choose_default_track(tracks)
        if default is None:
            self.track_combo.setCurrentIndex(-1)
            return
        for index in range(self.track_combo.count()):
            if self.track_combo.itemData(index) == default:
                self.track_combo.setCurrentIndex(index)
                return

    def _fail_locally(self, message: str) -> None:
        self.status_label.setText(message)
        self._set_state(TranscriptPanelState.FAILED)

    @Slot()
    def _thread_done(self) -> None:
        sender = self.sender()
        if not isinstance(sender, QThread):
            return
        thread = sender
        generation = thread.property("transcriptGeneration")
        thread.deleteLater()
        if self._thread is not thread:
            return
        was_cancelling = (
            self.state is TranscriptPanelState.CANCELLING or generation != self._generation
        )
        self._thread = None
        self._worker = None
        if was_cancelling:
            self.status_label.setText("Operação cancelada.")
            self._set_state(TranscriptPanelState.CANCELLED)
        else:
            self._apply_controls()
        self._apply_pending_video()
        self.shutdown_completed.emit()
        if self._close_after_shutdown:
            self._close_after_shutdown = False
            QTimer.singleShot(0, self.close)

    def _apply_pending_video(self) -> None:
        pending = self._pending_video
        if pending is not None and not self.is_busy():
            self._apply_video_context(*pending)

    def _set_state(self, state: TranscriptPanelState) -> None:
        self.state = state
        if state is TranscriptPanelState.DISCOVERING:
            self.status_label.setText("Buscando legendas disponíveis…")
            self.progress.setRange(0, 0)
        elif state is TranscriptPanelState.CANCELLING:
            self.status_label.setText("Cancelando operação…")
        self._apply_controls()
        self.state_changed.emit(state)

    def _apply_controls(self, *_args: object) -> None:
        active = self._submission.running or self.state in {
            TranscriptPanelState.DISCOVERING,
            TranscriptPanelState.CANCELLING,
        }
        self.discover_button.setEnabled(
            not active and self._discover is not None and self._video is not None
        )
        self.track_combo.setEnabled(not active and bool(self._tracks))
        self.format_combo.setEnabled(not active)
        self.batch_language_input.setEnabled(not active)
        self.language_combo.setEnabled(not active)
        self.batch_track_policy.setEnabled(not active)
        selected_count = len(tuple(self._selected_items()))
        self.enqueue_button.setText(
            f"Adicionar {selected_count} itens à fila" if selected_count > 1 else "Adicionar à fila"
        )
        can_enqueue_individual = (
            (self._enqueue_review is not None or self._enqueue_transcript is not None)
            and self._video is not None
            and isinstance(self.track_combo.currentData(), SubtitleTrack)
        )
        can_enqueue_selected = selected_count > 0 and self._enqueue_transcript_batch is not None
        self.enqueue_button.setEnabled(
            not active and (can_enqueue_selected or can_enqueue_individual)
        )
        cancellable = (
            self.state
            in {
                TranscriptPanelState.DISCOVERING,
            }
            and self._is_running()
        )
        self.cancel_button.setVisible(cancellable)
        self.cancel_button.setEnabled(cancellable)
        self.new_button.setEnabled(not active)
        self.progress.setVisible(active or self.state is TranscriptPanelState.COMPLETED)

    @Slot()
    def _language_changed(self) -> None:
        language = self.language_combo.currentData()
        if isinstance(language, str) and language != "__all__":
            for index in range(self.track_combo.count()):
                track = self.track_combo.itemData(index)
                if isinstance(track, SubtitleTrack) and track.language_code == language:
                    self.track_combo.setCurrentIndex(index)
                    break
        self.batch_language_input.setText(
            language if isinstance(language, str) and language != "__all__" else ""
        )
        self._apply_controls()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._apply_controls()
        if self._video is None and not tuple(self._selected_items()):
            self.status_label.setText("Selecione pelo menos um item ou analise um vídeo.")

    def _is_running(self) -> bool:
        return self._thread is not None and self._thread.isRunning()

    def _is_busy(self) -> bool:
        return self._is_running() or self._submission.running

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self.shutdown():
            self._close_after_shutdown = True
            event.ignore()
            return
        event.accept()
        super().closeEvent(event)


def _format_options() -> tuple[tuple[str, TranscriptFormat], ...]:
    return (
        ("Texto (.txt)", TranscriptFormat.TXT),
        ("Markdown (.md)", TranscriptFormat.MARKDOWN),
        ("SubRip (.srt)", TranscriptFormat.SRT),
        ("WebVTT (.vtt)", TranscriptFormat.VTT),
        ("JSON transcript_v1 (.json)", TranscriptFormat.JSON),
    )


def _selected_format(value: object) -> TranscriptFormat | None:
    if not isinstance(value, str):
        return None
    try:
        return TranscriptFormat(value)
    except (TypeError, ValueError):
        return None


def _batch_track_options() -> tuple[tuple[str, tuple[TrackType, bool]], ...]:
    return (
        ("Preferir manual; aceitar automática", (TrackType.MANUAL, True)),
        ("Somente manual", (TrackType.MANUAL, False)),
        ("Preferir automática; aceitar manual", (TrackType.AUTOMATIC, True)),
        ("Somente automática", (TrackType.AUTOMATIC, False)),
    )


def _format_track(track: SubtitleTrack) -> str:
    language_name = getattr(track, "language_name", None) or track.language_code
    kind = getattr(track.track_type, "value", str(track.track_type))
    kind_label = "manual" if kind == "manual" else "automática"
    return f"{language_name} ({track.language_code}) — {kind_label}"


def _format_language(language_name: str, language_code: str) -> str:
    if language_name.casefold() == language_code.casefold():
        return language_code
    return f"{language_name} — {language_code}"


def _unavailable_discovery(_video_id: str, _title: str) -> Sequence[SubtitleTrack]:
    raise RuntimeError("Descoberta indisponível")

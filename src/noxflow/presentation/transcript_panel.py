from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from contextlib import suppress
from enum import StrEnum

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent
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

from noxflow.application.transcripts import (
    BatchTranscriptPolicy,
    TranscriptResult,
)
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

_LOG = logging.getLogger(__name__)

DiscoverOperation = Callable[[str, str], Sequence[SubtitleTrack]]
GenerateOperation = Callable[[str, str, SubtitleTrack, TranscriptFormat], object]
BatchOperation = Callable[
    [
        Sequence[tuple[str, str]],
        BatchTranscriptPolicy,
        Callable[[TranscriptResult, int, int], None],
    ],
    Sequence[TranscriptResult],
]
SelectedItemsProvider = Callable[[], Sequence[SourceItem]]
EnqueueTranscriptOperation = Callable[[str, str, SubtitleTrack, TranscriptFormat], object]
EnqueueTranscriptBatchOperation = Callable[[Sequence[SourceItem], BatchTranscriptPolicy], object]


class TranscriptPanelState(StrEnum):
    IDLE = "idle"
    DISCOVERING = "discovering"
    READY = "ready"
    GENERATING = "generating"
    BATCH = "batch"
    CANCELLING = "cancelling"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class _TranscriptWorker(QObject):
    completed = Signal(object, int, str)
    failed = Signal(object, int)
    progress = Signal(int, int, str, int)
    finished = Signal()

    def __init__(
        self,
        *,
        kind: str,
        prepare: Callable[[], None],
        discover: DiscoverOperation,
        generate: GenerateOperation,
        generate_batch: BatchOperation | None,
        generation: int,
        video: tuple[str, str] | None = None,
        track: SubtitleTrack | None = None,
        output_format: TranscriptFormat | None = None,
        items: Sequence[SourceItem] = (),
        batch_policy: BatchTranscriptPolicy | None = None,
    ) -> None:
        super().__init__()
        self._kind = kind
        self._prepare = prepare
        self._discover = discover
        self._generate = generate
        self._generate_batch = generate_batch
        self._generation = generation
        self._video = video
        self._track = track
        self._format = output_format
        self._items = tuple(items)
        self._batch_policy = batch_policy

    @Slot()
    def run(self) -> None:
        try:
            self._prepare()
            result: object
            if self._kind == "discover":
                assert self._video is not None
                result = tuple(self._discover(*self._video))
            elif self._kind == "generate":
                assert self._video is not None
                assert self._track is not None
                assert self._format is not None
                result = self._generate(
                    *self._video,
                    self._track,
                    self._format,
                )
            else:
                assert self._batch_policy is not None
                result = self._run_batch(self._batch_policy)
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

    def _run_batch(self, policy: BatchTranscriptPolicy) -> tuple[str, ...]:
        if self._generate_batch is not None:
            videos = tuple((item.video_id, item.title) for item in self._items)

            def report(result: TranscriptResult, current: int, total: int) -> None:
                self.progress.emit(
                    current,
                    total,
                    f"{result.title}: {_format_result(result)}",
                    self._generation,
                )

            results = self._generate_batch(videos, policy, report)
            return tuple(f"{result.title}: {_format_result(result)}" for result in results)

        lines: list[str] = []
        total = len(self._items)
        for index, item in enumerate(self._items, start=1):
            try:
                tracks = tuple(self._discover(item.video_id, item.title))
                track = choose_default_track(tracks)
                if track is None:
                    line = f"{item.title}: sem legenda em português"
                else:
                    value = self._generate(
                        item.video_id,
                        item.title,
                        track,
                        policy.format,
                    )
                    line = f"{item.title}: {_format_result(value)}"
            except TranscriptError as error:
                line = f"{item.title}: {error.user_message}"
            lines.append(line)
            self.progress.emit(index, total, line, self._generation)
        return tuple(lines)


class TranscriptPanel(QWidget):
    state_changed = Signal(object)
    discovery_completed = Signal(object)
    generation_completed = Signal(object)
    shutdown_completed = Signal()

    def __init__(
        self,
        discover: DiscoverOperation | None = None,
        generate: GenerateOperation | None = None,
        generate_batch: BatchOperation | None = None,
        cancel: Callable[[], None] | None = None,
        prepare: Callable[[], None] | None = None,
        selected_items: SelectedItemsProvider | None = None,
        enqueue_transcript: EnqueueTranscriptOperation | None = None,
        enqueue_transcript_batch: EnqueueTranscriptBatchOperation | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("transcriptPanel")
        self._discover = discover
        self._generate = generate
        self._generate_batch = generate_batch
        self._cancel = cancel or (lambda: None)
        self._prepare = prepare or (lambda: None)
        self._selected_items = selected_items or (lambda: ())
        self._enqueue_transcript = enqueue_transcript
        self._enqueue_transcript_batch = enqueue_transcript_batch
        self._video: tuple[str, str] | None = None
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
        self.track_combo = QComboBox()
        self.track_combo.setObjectName("transcriptTrack")
        self.track_combo.setAccessibleName("Legenda manual ou automática")
        self.track_combo.setPlaceholderText("Escolha uma legenda")
        self.format_combo = QComboBox()
        self.format_combo.setObjectName("transcriptFormat")
        self.format_combo.setAccessibleName("Formato da transcrição")
        for label, output_format in _format_options():
            self.format_combo.addItem(label, output_format)
        self.batch_language_input = QLineEdit()
        self.batch_language_input.setObjectName("transcriptBatchLanguage")
        self.batch_language_input.setPlaceholderText("vazio = preferir português; ex.: pt-BR, en")
        self.batch_track_policy = QComboBox()
        self.batch_track_policy.setObjectName("transcriptBatchTrackPolicy")
        for label, track_policy in _batch_track_options():
            self.batch_track_policy.addItem(label, track_policy)
        self.generate_button = QPushButton("Gerar transcrição")
        self.generate_button.setObjectName("generateTranscript")
        self.batch_button = QPushButton("Gerar para selecionados")
        self.batch_button.setObjectName("generateSelectedTranscripts")
        self.enqueue_button = QPushButton("Adicionar transcrição à fila")
        self.enqueue_button.setObjectName("enqueueTranscript")
        self.enqueue_batch_button = QPushButton("Adicionar selecionados à fila")
        self.enqueue_batch_button.setObjectName("enqueueSelectedTranscripts")
        self.cancel_button = QPushButton("Cancelar")
        self.cancel_button.setObjectName("cancelTranscripts")
        self.new_button = QPushButton("Nova operação")
        self.new_button.setObjectName("newTranscriptOperation")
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
        form.addRow("Legenda", self.track_combo)
        form.addRow("Formato", self.format_combo)
        form.addRow("Idioma do lote", self.batch_language_input)
        form.addRow("Tipo no lote", self.batch_track_policy)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        for widget in (
            self.discover_button,
            self.generate_button,
            self.batch_button,
            self.enqueue_button,
            self.enqueue_batch_button,
            self.cancel_button,
            self.new_button,
            self.status_label,
            self.progress,
            self.results,
        ):
            layout.addWidget(widget)

        self.discover_button.clicked.connect(self.start_discovery)
        self.generate_button.clicked.connect(self.start_generation)
        self.batch_button.clicked.connect(self.start_batch)
        self.enqueue_button.clicked.connect(self.enqueue_individual)
        self.enqueue_batch_button.clicked.connect(self.enqueue_selected)
        self.cancel_button.clicked.connect(self.cancel_operation)
        self.new_button.clicked.connect(self.clear_operation)
        self.track_combo.currentIndexChanged.connect(self._apply_controls)
        self._apply_controls()
        self._submission.completed.connect(self._submission_completed)
        self._submission.failed.connect(self._submission_failed)
        self._submission.finished.connect(self._submission_finished)

    @Slot(object)
    def set_video(self, metadata: object) -> None:
        if not isinstance(metadata, VideoMetadata) or self._is_running():
            return
        self.set_video_context(metadata.video_id, metadata.title)

    def set_video_context(self, video_id: str, title: str) -> None:
        if self._is_running():
            return
        self._generation += 1
        self._video = (video_id, title)
        self._tracks = ()
        self.track_combo.clear()
        self.video_label.setText(f"{title} ({video_id})")
        self.status_label.setText("Vídeo pronto para buscar legendas.")
        self._set_state(TranscriptPanelState.IDLE)

    @Slot()
    def start_discovery(self) -> None:
        if self._is_running() or self._discover is None or self._video is None:
            if self._video is None:
                self._fail_locally("Analise primeiro um vídeo individual.")
            return
        self.results.clear()
        self._start_worker(kind="discover", video=self._video)
        self._set_state(TranscriptPanelState.DISCOVERING)

    @Slot()
    def start_generation(self) -> None:
        if self._is_running() or self._generate is None or self._video is None:
            return
        track = self.track_combo.currentData()
        output_format = _selected_format(self.format_combo.currentData())
        if not isinstance(track, SubtitleTrack):
            self._fail_locally("Escolha explicitamente uma legenda disponível.")
            return
        if output_format is None:
            self._fail_locally("Escolha um formato de saída.")
            return
        self.results.clear()
        self._start_worker(
            kind="generate",
            video=self._video,
            track=track,
            output_format=output_format,
        )
        self._set_state(TranscriptPanelState.GENERATING)

    @Slot()
    def start_batch(self) -> None:
        if self._is_running() or self._discover is None or self._generate is None:
            return
        items = tuple(self._selected_items())
        if not items:
            self._fail_locally("Não há vídeos selecionados na análise de origem.")
            return
        output_format = _selected_format(self.format_combo.currentData())
        if output_format is None:
            self._fail_locally("Escolha um formato de saída.")
            return
        self.results.clear()
        self.progress.setRange(0, len(items))
        self.progress.setValue(0)
        track_policy = self.batch_track_policy.currentData()
        if (
            not isinstance(track_policy, tuple)
            or len(track_policy) != 2
            or not isinstance(track_policy[0], TrackType)
            or not isinstance(track_policy[1], bool)
        ):
            self._fail_locally("Escolha uma política de faixa para o lote.")
            return
        language_code = self.batch_language_input.text().strip() or None
        policy = BatchTranscriptPolicy(
            format=output_format,
            language_code=language_code,
            preferred_track_type=track_policy[0],
            allow_same_language_type_fallback=track_policy[1],
        )
        self._start_worker(kind="batch", items=items, batch_policy=policy)
        self._set_state(TranscriptPanelState.BATCH)

    @Slot()
    def enqueue_individual(self) -> None:
        if self._is_busy() or self._video is None or self._enqueue_transcript is None:
            return
        track = self.track_combo.currentData()
        output_format = _selected_format(self.format_combo.currentData())
        if not isinstance(track, SubtitleTrack) or output_format is None:
            self._fail_locally("Escolha uma legenda e um formato de saída.")
            return
        enqueue = self._enqueue_transcript
        video = self._video
        assert enqueue is not None and video is not None
        self.status_label.setText("Adicionando o Job à fila…")
        self._submission_expected_count = 1
        self._submission.start(lambda: enqueue(*video, track, output_format))
        self._apply_controls()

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
        policy = BatchTranscriptPolicy(
            output_format,
            self.batch_language_input.text().strip() or None,
            track_policy[0],
            track_policy[1],
        )
        enqueue_batch = self._enqueue_transcript_batch
        assert enqueue_batch is not None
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
            with suppress(RuntimeError):
                worker.progress.disconnect(self._progress)
        thread.requestInterruption()
        thread.quit()
        return False

    def _start_worker(
        self,
        *,
        kind: str,
        video: tuple[str, str] | None = None,
        track: SubtitleTrack | None = None,
        output_format: TranscriptFormat | None = None,
        items: Sequence[SourceItem] = (),
        batch_policy: BatchTranscriptPolicy | None = None,
    ) -> None:
        self._generation += 1
        generation = self._generation
        thread = QThread(self)
        worker = _TranscriptWorker(
            kind=kind,
            prepare=self._prepare,
            discover=self._discover or _unavailable_discovery,
            generate=self._generate or _unavailable_generation,
            generate_batch=self._generate_batch,
            generation=generation,
            video=video,
            track=track,
            output_format=output_format,
            items=items,
            batch_policy=batch_policy,
        )
        worker.moveToThread(thread)
        thread.setProperty("transcriptGeneration", generation)
        thread.started.connect(worker.run)
        worker.completed.connect(self._complete)
        worker.failed.connect(self._fail)
        worker.progress.connect(self._progress)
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
        if kind == "batch":
            if not isinstance(value, (tuple, list)):
                self._fail(None, generation)
                return
            lines = tuple(str(line) for line in value)
            self.results.setPlainText("\n".join(lines))
            self.status_label.setText(f"Lote concluído: {len(lines)} vídeo(s) processado(s).")
        else:
            self.results.setPlainText(_format_result(value))
            self.status_label.setText("Transcrição concluída.")
        self._set_state(TranscriptPanelState.COMPLETED)
        self.generation_completed.emit(value)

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

    @Slot(int, int, str, int)
    def _progress(self, current: int, total: int, line: str, generation: int) -> None:
        if generation != self._generation or self.state is TranscriptPanelState.CANCELLING:
            return
        self.progress.setRange(0, total)
        self.progress.setValue(current)
        self.status_label.setText(f"Processando lote: {current}/{total}")
        self.results.appendPlainText(line)

    def _show_tracks(self, tracks: Sequence[SubtitleTrack]) -> None:
        self.track_combo.clear()
        for track in tracks:
            self.track_combo.addItem(_format_track(track), track)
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
        self.shutdown_completed.emit()
        if self._close_after_shutdown:
            self._close_after_shutdown = False
            QTimer.singleShot(0, self.close)

    def _set_state(self, state: TranscriptPanelState) -> None:
        self.state = state
        if state is TranscriptPanelState.DISCOVERING:
            self.status_label.setText("Buscando legendas disponíveis…")
            self.progress.setRange(0, 0)
        elif state is TranscriptPanelState.GENERATING:
            self.status_label.setText("Obtendo e gerando transcrição…")
            self.progress.setRange(0, 0)
        elif state is TranscriptPanelState.BATCH:
            self.status_label.setText("Processando lote sequencial…")
        elif state is TranscriptPanelState.CANCELLING:
            self.status_label.setText("Cancelando operação…")
        self._apply_controls()
        self.state_changed.emit(state)

    def _apply_controls(self, *_args: object) -> None:
        active = self._submission.running or self.state in {
            TranscriptPanelState.DISCOVERING,
            TranscriptPanelState.GENERATING,
            TranscriptPanelState.BATCH,
            TranscriptPanelState.CANCELLING,
        }
        self.discover_button.setEnabled(
            not active and self._discover is not None and self._video is not None
        )
        self.track_combo.setEnabled(not active and bool(self._tracks))
        self.format_combo.setEnabled(not active)
        self.batch_language_input.setEnabled(not active)
        self.batch_track_policy.setEnabled(not active)
        self.generate_button.setEnabled(
            not active
            and self._generate is not None
            and isinstance(self.track_combo.currentData(), SubtitleTrack)
        )
        self.batch_button.setEnabled(
            not active and self._discover is not None and self._generate is not None
        )
        self.enqueue_button.setEnabled(
            not active
            and self._enqueue_transcript is not None
            and self._video is not None
            and isinstance(self.track_combo.currentData(), SubtitleTrack)
        )
        self.enqueue_batch_button.setEnabled(
            not active and self._enqueue_transcript_batch is not None
        )
        self.cancel_button.setEnabled(
            self.state
            in {
                TranscriptPanelState.DISCOVERING,
                TranscriptPanelState.GENERATING,
                TranscriptPanelState.BATCH,
            }
            and self._is_running()
        )
        self.new_button.setEnabled(not active)
        self.progress.setVisible(active or self.state is TranscriptPanelState.COMPLETED)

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


def _format_result(value: object) -> str:
    error = getattr(value, "error", None)
    if isinstance(error, TranscriptError):
        return error.user_message
    path = getattr(value, "relative_path", None)
    if path is not None:
        state = getattr(value, "state", None)
        reused = " (já existente)" if getattr(state, "value", state) == "duplicate" else ""
        return f"{path}{reused}"
    state = getattr(value, "state", None)
    state_value = getattr(state, "value", state)
    labels = {
        "cancelled": "cancelada",
        "no_subtitles": "nenhuma transcrição disponível",
        "failed": "falhou",
        "completed": "concluída",
        "duplicate": "já existente",
    }
    if state_value in labels:
        return labels[state_value]
    return str(value)


def _unavailable_discovery(_video_id: str, _title: str) -> Sequence[SubtitleTrack]:
    raise RuntimeError("Descoberta indisponível")


def _unavailable_generation(
    _video_id: str,
    _title: str,
    _track: SubtitleTrack,
    _output_format: TranscriptFormat,
) -> object:
    raise RuntimeError("Geração indisponível")

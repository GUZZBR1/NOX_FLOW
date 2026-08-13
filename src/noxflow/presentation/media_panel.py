"""Responsive M5 video and MP3 controls over application-level callables."""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass
from enum import StrEnum
from threading import Event

from PySide6.QtCore import QObject, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from noxflow.domain.media import (
    MediaError,
    MediaFormat,
    MediaMetadata,
    MP3Bitrate,
    MP3Profile,
    VideoOutputPlan,
    VideoProfile,
    VideoProfileRequest,
)
from noxflow.domain.source import SourceItem
from noxflow.domain.video import VideoMetadata
from noxflow.presentation.async_action import AsyncAction

_LOG = logging.getLogger(__name__)

DiscoverFormatsOperation = Callable[[str], Sequence[MediaFormat]]
PlanVideoOperation = Callable[[Sequence[MediaFormat], VideoProfileRequest], VideoOutputPlan]
GenerateVideoOperation = Callable[[MediaMetadata, VideoOutputPlan, bool], object]
GenerateMP3Operation = Callable[[MediaMetadata, MP3Profile], object]
SelectedItemsProvider = Callable[[], Sequence[SourceItem]]
EnqueueMediaOperation = Callable[
    [MediaMetadata, VideoOutputPlan | None, MP3Profile | None, bool], object
]
EnqueueExactMediaOperation = Callable[
    [MediaMetadata, VideoOutputPlan | None, MP3Profile | None, bool, Sequence[MediaFormat]], object
]
EnqueueMediaBatchOperation = Callable[
    [Sequence[SourceItem], VideoProfileRequest | None, MP3Profile | None, bool], object
]


class MediaPanelState(StrEnum):
    IDLE = "idle"
    DISCOVERING = "discovering"
    READY = "ready"
    PROCESSING = "processing"
    BATCH = "batch"
    CANCELLING = "cancelling"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class _PlanChoice:
    request: VideoProfileRequest
    plan: VideoOutputPlan
    label: str


class _MediaWorker(QObject):
    completed = Signal(object, int, str)
    failed = Signal(object, int)
    progress = Signal(int, int, str, int)
    transcode_confirmation = Signal(str, str, int)
    finished = Signal()

    def __init__(
        self,
        *,
        kind: str,
        generation: int,
        prepare: Callable[[], None],
        discover: DiscoverFormatsOperation,
        plan_video: PlanVideoOperation,
        generate_video: GenerateVideoOperation | None,
        generate_mp3: GenerateMP3Operation | None,
        video: MediaMetadata | None = None,
        items: Sequence[SourceItem] = (),
        request: VideoProfileRequest | None = None,
        plan: VideoOutputPlan | None = None,
        make_video: bool = False,
        make_mp3: bool = False,
        mp3_profile: MP3Profile | None = None,
    ) -> None:
        super().__init__()
        self._kind = kind
        self._generation = generation
        self._prepare = prepare
        self._discover = discover
        self._plan_video = plan_video
        self._generate_video = generate_video
        self._generate_mp3 = generate_mp3
        self._video = video
        self._items = tuple(items)
        self._request = request
        self._plan = plan
        self._make_video = make_video
        self._make_mp3 = make_mp3
        self._mp3_profile = mp3_profile
        self._confirmation = Event()
        self._transcode_approved = False

    def resolve_transcode(self, approved: bool) -> None:
        self._transcode_approved = approved
        self._confirmation.set()

    @Slot()
    def run(self) -> None:
        try:
            self._prepare()
            if self._kind == "discover":
                assert self._video is not None
                formats = tuple(self._discover(self._video.video_id))
                choices = _build_plan_choices(formats, self._plan_video)
                self.completed.emit((formats, choices), self._generation, self._kind)
            elif self._kind == "individual":
                assert self._video is not None
                lines = self._process_one(self._video, self._plan)
                self.completed.emit(lines, self._generation, self._kind)
            else:
                lines = self._process_batch()
                self.completed.emit(lines, self._generation, self._kind)
        except MediaError as exc:
            if exc.technical_detail:
                _LOG.warning("Falha de mídia (%s): %s", exc.code.value, exc.technical_detail)
            self.failed.emit(exc, self._generation)
        except Exception:
            _LOG.exception("Falha interna inesperada no painel de mídia")
            self.failed.emit(None, self._generation)
        finally:
            self.finished.emit()

    def _process_batch(self) -> tuple[str, ...]:
        assert self._request is not None or not self._make_video
        lines: list[str] = []
        total = len(self._items)
        for index, item in enumerate(self._items, start=1):
            metadata = _metadata_from_source(item)
            plan: VideoOutputPlan | None = None
            if self._make_video:
                try:
                    formats = tuple(self._discover(item.video_id))
                    assert self._request is not None
                    plan = self._plan_video(formats, self._request)
                except MediaError as exc:
                    line = f"{item.title} — vídeo: {exc.user_message}"
                    if self._make_mp3:
                        line = (
                            f"{line}; {_run_mp3(self._generate_mp3, metadata, self._mp3_profile)}"
                        )
                    lines.append(line)
                    self.progress.emit(index, total, line, self._generation)
                    continue
            item_lines = self._process_one(metadata, plan)
            line = f"{item.title} — {'; '.join(item_lines)}"
            lines.append(line)
            self.progress.emit(index, total, line, self._generation)
        return tuple(lines)

    def _process_one(
        self, metadata: MediaMetadata, plan: VideoOutputPlan | None
    ) -> tuple[str, ...]:
        lines: list[str] = []
        if self._make_video:
            assert plan is not None
            if plan.needs_video_transcode:
                self._confirmation.clear()
                self._transcode_approved = False
                warning = " ".join(plan.warnings) or (
                    "Esta saída exige recodificação de vídeo, com maior uso de CPU/tempo "
                    "e possível perda de qualidade."
                )
                self.transcode_confirmation.emit(metadata.title, warning, self._generation)
                self._confirmation.wait()
                if not self._transcode_approved:
                    lines.append("vídeo não iniciado: recodificação não confirmada")
                else:
                    lines.append(_run_video(self._generate_video, metadata, plan, True))
            else:
                lines.append(_run_video(self._generate_video, metadata, plan, False))
        if self._make_mp3:
            lines.append(_run_mp3(self._generate_mp3, metadata, self._mp3_profile))
        return tuple(lines)


class MediaPanel(QWidget):
    """Global, on-demand media panel shared by individual and M3 selections."""

    state_changed = Signal(object)
    discovery_completed = Signal(object)
    generation_completed = Signal(object)
    shutdown_completed = Signal()

    def __init__(
        self,
        discover_formats: DiscoverFormatsOperation | None = None,
        plan_video: PlanVideoOperation | None = None,
        generate_video: GenerateVideoOperation | None = None,
        generate_mp3: GenerateMP3Operation | None = None,
        cancel: Callable[[], None] | None = None,
        prepare: Callable[[], None] | None = None,
        selected_items: SelectedItemsProvider | None = None,
        enqueue_media: EnqueueMediaOperation | None = None,
        enqueue_exact_media: EnqueueExactMediaOperation | None = None,
        enqueue_media_batch: EnqueueMediaBatchOperation | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("mediaPanel")
        self._discover = discover_formats
        self._plan_video = plan_video
        self._generate_video = generate_video
        self._generate_mp3 = generate_mp3
        self._cancel = cancel or (lambda: None)
        self._prepare = prepare or (lambda: None)
        self._selected_items = selected_items or (lambda: ())
        self._enqueue_media = enqueue_media
        self._enqueue_exact_media = enqueue_exact_media
        self._enqueue_media_batch = enqueue_media_batch
        self._video: MediaMetadata | None = None
        self._formats: tuple[MediaFormat, ...] = ()
        self._thread: QThread | None = None
        self._worker: _MediaWorker | None = None
        self._generation = 0
        self._close_after_shutdown = False
        self.state = MediaPanelState.IDLE
        self._submission = AsyncAction(self)
        self._submission_expected_count = 1

        self.video_label = QLabel("Nenhum vídeo individual analisado.")
        self.video_label.setObjectName("mediaVideo")
        self.video_label.setWordWrap(True)
        self.discover_button = QPushButton("Analisar formatos reais")
        self.discover_button.setObjectName("discoverMediaFormats")
        self.discover_button.setAccessibleName("Analisar formatos reais disponíveis")
        self.profile_combo = QComboBox()
        self.profile_combo.setObjectName("mediaVideoProfile")
        self.profile_combo.setAccessibleName("Qualidade e formato do vídeo")
        self.profile_combo.setPlaceholderText("Escolha um perfil")
        self._reset_profile_defaults()
        self.video_checkbox = QCheckBox("Gerar vídeo")
        self.video_checkbox.setObjectName("generateVideoEnabled")
        self.video_checkbox.setChecked(True)
        self.mp3_checkbox = QCheckBox("Gerar MP3")
        self.mp3_checkbox.setObjectName("generateMP3Enabled")
        self.bitrate_combo = QComboBox()
        self.bitrate_combo.setObjectName("mediaMP3Bitrate")
        self.bitrate_combo.setAccessibleName("Qualidade do MP3")
        for bitrate in MP3Bitrate:
            self.bitrate_combo.addItem(f"{int(bitrate)} kbps", bitrate)
        self.bitrate_combo.setCurrentIndex(self.bitrate_combo.findData(MP3Bitrate.KBPS_192))
        self.cover_checkbox = QCheckBox("Incorporar miniatura")
        self.cover_checkbox.setObjectName("mediaEmbedThumbnail")
        self.cover_checkbox.setChecked(True)
        self.warning_label = QLabel()
        self.warning_label.setObjectName("mediaWarning")
        self.warning_label.setWordWrap(True)
        self.start_button = QPushButton("Gerar para o vídeo")
        self.start_button.setObjectName("generateIndividualMedia")
        self.batch_button = QPushButton("Gerar para selecionados")
        self.batch_button.setObjectName("generateSelectedMedia")
        self.enqueue_button = QPushButton("Adicionar vídeo à fila")
        self.enqueue_button.setObjectName("enqueueIndividualMedia")
        self.enqueue_batch_button = QPushButton("Adicionar selecionados à fila")
        self.enqueue_batch_button.setObjectName("enqueueSelectedMedia")
        self.cancel_button = QPushButton("Cancelar")
        self.cancel_button.setObjectName("cancelMedia")
        self.new_button = QPushButton("Nova operação")
        self.new_button.setObjectName("newMediaOperation")
        self.status_label = QLabel(
            "Analise um vídeo ou selecione itens; formatos completos são buscados sob demanda."
        )
        self.status_label.setObjectName("mediaStatus")
        self.status_label.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setObjectName("mediaProgress")
        self.results = QPlainTextEdit()
        self.results.setObjectName("mediaResults")
        self.results.setReadOnly(True)
        self.results.setPlaceholderText("Arquivos gerados, avisos e falhas aparecerão aqui.")

        form = QFormLayout()
        form.addRow("Vídeo", self.video_label)
        form.addRow("Qualidade", self.profile_combo)
        form.addRow("Saída de vídeo", self.video_checkbox)
        form.addRow("Saída de áudio", self.mp3_checkbox)
        form.addRow("Qualidade MP3", self.bitrate_combo)
        form.addRow("Capa MP3", self.cover_checkbox)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        for widget in (
            self.discover_button,
            self.warning_label,
            self.start_button,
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
        self.start_button.clicked.connect(self.start_individual)
        self.batch_button.clicked.connect(self.start_batch)
        self.enqueue_button.clicked.connect(self.enqueue_individual)
        self.enqueue_batch_button.clicked.connect(self.enqueue_selected)
        self.cancel_button.clicked.connect(self.cancel_operation)
        self.new_button.clicked.connect(self.clear_operation)
        self.profile_combo.currentIndexChanged.connect(self._update_warning)
        self.video_checkbox.toggled.connect(self._apply_controls)
        self.mp3_checkbox.toggled.connect(self._apply_controls)
        self.bitrate_combo.currentIndexChanged.connect(self._update_warning)
        self._apply_controls()
        self._submission.completed.connect(self._submission_completed)
        self._submission.failed.connect(self._submission_failed)
        self._submission.finished.connect(self._submission_finished)

    @Slot(object)
    def set_video(self, metadata: object) -> None:
        if not isinstance(metadata, VideoMetadata) or self._is_running():
            return
        self._generation += 1
        self._video = _metadata_from_video(metadata)
        self._formats = ()
        self._reset_profile_defaults()
        self.video_label.setText(f"{metadata.title} ({metadata.video_id})")
        self.status_label.setText("Vídeo pronto para analisar formatos sob demanda.")
        self.results.clear()
        self._set_state(MediaPanelState.IDLE)

    @Slot()
    def start_discovery(self) -> None:
        if self._is_running():
            return
        if self._video is None:
            self._fail_locally("Analise primeiro um vídeo individual.")
            return
        if self._discover is None or self._plan_video is None:
            self._fail_locally("A análise de formatos não está disponível.")
            return
        self.results.clear()
        self._start_worker("discover", video=self._video)
        self._set_state(MediaPanelState.DISCOVERING)

    @Slot()
    def start_individual(self) -> None:
        if self._is_running() or self._video is None:
            if self._video is None:
                self._fail_locally("Analise primeiro um vídeo individual.")
            return
        make_video, make_mp3 = self._requested_outputs()
        if not make_video and not make_mp3:
            self._fail_locally("Escolha vídeo e/ou MP3.")
            return
        choice = self._selected_choice()
        if make_video and choice is None:
            self._fail_locally("Analise os formatos e escolha uma qualidade real de vídeo.")
            return
        if make_video and self._generate_video is None:
            self._fail_locally("A geração de vídeo não está disponível.")
            return
        if make_mp3 and self._generate_mp3 is None:
            self._fail_locally("A geração de MP3 não está disponível.")
            return
        self.results.clear()
        self._start_worker(
            "individual",
            video=self._video,
            plan=choice.plan if choice is not None else None,
            make_video=make_video,
            make_mp3=make_mp3,
            mp3_profile=self._mp3_profile(),
        )
        self._set_state(MediaPanelState.PROCESSING)

    @Slot()
    def start_batch(self) -> None:
        if self._is_running():
            return
        items = tuple(self._selected_items())
        if not items:
            self._fail_locally("Não há vídeos selecionados na análise de origem.")
            return
        make_video, make_mp3 = self._requested_outputs()
        if not make_video and not make_mp3:
            self._fail_locally("Escolha vídeo e/ou MP3.")
            return
        request = self._selected_request()
        if make_video and (
            self._discover is None or self._plan_video is None or self._generate_video is None
        ):
            self._fail_locally("A geração de vídeo não está disponível.")
            return
        if make_mp3 and self._generate_mp3 is None:
            self._fail_locally("A geração de MP3 não está disponível.")
            return
        self.results.clear()
        self.progress.setRange(0, len(items))
        self.progress.setValue(0)
        self._start_worker(
            "batch",
            items=items,
            request=request,
            make_video=make_video,
            make_mp3=make_mp3,
            mp3_profile=self._mp3_profile(),
        )
        self._set_state(MediaPanelState.BATCH)

    @Slot()
    def enqueue_individual(self) -> None:
        if (
            self._is_busy()
            or self._video is None
            or (self._enqueue_media is None and self._enqueue_exact_media is None)
        ):
            if self._video is None:
                self._fail_locally("Analise primeiro um vídeo individual.")
            return
        make_video, make_mp3 = self._requested_outputs()
        choice = self._selected_choice()
        if not make_video and not make_mp3:
            self._fail_locally("Escolha vídeo e/ou MP3.")
            return
        if make_video and choice is None:
            self._fail_locally("Analise os formatos e escolha uma qualidade real de vídeo.")
            return
        confirmed = not make_video or choice is None or not choice.plan.needs_video_transcode
        if not confirmed:
            confirmed = self._confirm_queue_transcode()
        if not confirmed:
            return
        arguments = (
            self._video,
            choice.plan if make_video and choice is not None else None,
            self._mp3_profile() if make_mp3 else None,
            confirmed,
        )

        def submit() -> object:
            if self._enqueue_exact_media is not None:
                return self._enqueue_exact_media(*arguments, self._formats)
            assert self._enqueue_media is not None
            return self._enqueue_media(*arguments)

        self.status_label.setText("Adicionando o Job à fila…")
        self._submission_expected_count = 1
        self._submission.start(submit)
        self._apply_controls()

    @Slot()
    def enqueue_selected(self) -> None:
        if self._is_busy() or self._enqueue_media_batch is None:
            return
        items = tuple(self._selected_items())
        if not items:
            self._fail_locally("Não há vídeos selecionados na análise de origem.")
            return
        make_video, make_mp3 = self._requested_outputs()
        if not make_video and not make_mp3:
            self._fail_locally("Escolha vídeo e/ou MP3.")
            return
        confirmed = not make_video or self._confirm_queue_transcode()
        if not confirmed:
            return
        enqueue_batch = self._enqueue_media_batch
        assert enqueue_batch is not None

        def submit() -> object:
            return enqueue_batch(
                items,
                self._selected_request() if make_video else None,
                self._mp3_profile() if make_mp3 else None,
                confirmed,
            )

        self.status_label.setText(
            f"Preparação assíncrona de {len(items)} Job(s) iniciada; acompanhe na aba Fila."
        )
        self._submission_expected_count = len(items)
        self._submission.start(submit)
        self._apply_controls()

    @Slot(object)
    def _submission_completed(self, value: object) -> None:
        count = len(value) if isinstance(value, tuple) else self._submission_expected_count
        self.status_label.setText(f"{count} Job(s) persistido(s) e adicionado(s) à fila.")

    @Slot(str)
    def _submission_failed(self, _message: str) -> None:
        _LOG.warning("Falha assíncrona ao adicionar mídia à fila")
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

    def _confirm_queue_transcode(self) -> bool:
        answer = QMessageBox.warning(
            self,
            "Possível recodificação de vídeo",
            "O plano de um ou mais vídeos pode exigir recodificação, com maior uso "
            "de CPU/tempo e possível perda de qualidade. Adicionar à fila?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    @Slot()
    def cancel_operation(self) -> None:
        if not self._is_running() or self.state is MediaPanelState.CANCELLING:
            return
        worker = self._worker
        if worker is not None:
            worker.resolve_transcode(False)
        self._set_state(MediaPanelState.CANCELLING)
        self._cancel()

    @Slot()
    def clear_operation(self) -> None:
        if self._is_running():
            return
        self._generation += 1
        self.results.clear()
        self.progress.setValue(0)
        self.status_label.setText("Pronto para uma nova operação.")
        self._set_state(MediaPanelState.READY if self._formats else MediaPanelState.IDLE)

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
            worker.resolve_transcode(False)
            with suppress(RuntimeError):
                worker.completed.disconnect(self._complete)
            with suppress(RuntimeError):
                worker.failed.disconnect(self._fail)
            with suppress(RuntimeError):
                worker.progress.disconnect(self._progress)
            with suppress(RuntimeError):
                worker.transcode_confirmation.disconnect(self._confirm_transcode)
        thread.requestInterruption()
        thread.quit()
        return False

    def _start_worker(
        self,
        kind: str,
        *,
        video: MediaMetadata | None = None,
        items: Sequence[SourceItem] = (),
        request: VideoProfileRequest | None = None,
        plan: VideoOutputPlan | None = None,
        make_video: bool = False,
        make_mp3: bool = False,
        mp3_profile: MP3Profile | None = None,
    ) -> None:
        assert self._discover is not None
        assert self._plan_video is not None
        self._generation += 1
        generation = self._generation
        thread = QThread(self)
        worker = _MediaWorker(
            kind=kind,
            generation=generation,
            prepare=self._prepare,
            discover=self._discover,
            plan_video=self._plan_video,
            generate_video=self._generate_video,
            generate_mp3=self._generate_mp3,
            video=video,
            items=items,
            request=request,
            plan=plan,
            make_video=make_video,
            make_mp3=make_mp3,
            mp3_profile=mp3_profile,
        )
        worker.moveToThread(thread)
        thread.setProperty("mediaGeneration", generation)
        thread.started.connect(worker.run)
        worker.completed.connect(self._complete)
        worker.failed.connect(self._fail)
        worker.progress.connect(self._progress)
        worker.transcode_confirmation.connect(self._confirm_transcode)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._thread_done)
        self._thread = thread
        self._worker = worker
        thread.start()

    @Slot(object, int, str)
    def _complete(self, value: object, generation: int, kind: str) -> None:
        if generation != self._generation or self.state is MediaPanelState.CANCELLING:
            return
        if kind == "discover":
            if not isinstance(value, tuple) or len(value) != 2:
                self._fail(None, generation)
                return
            raw_formats, raw_choices = value
            if not isinstance(raw_formats, tuple) or not isinstance(raw_choices, tuple):
                self._fail(None, generation)
                return
            self._formats = tuple(item for item in raw_formats if isinstance(item, MediaFormat))
            choices = tuple(item for item in raw_choices if isinstance(item, _PlanChoice))
            self.profile_combo.clear()
            for choice in choices:
                self.profile_combo.addItem(choice.label, choice)
            if choices:
                self.profile_combo.setCurrentIndex(0)
                self.status_label.setText(
                    f"{len(self._formats)} formato(s) real(is); "
                    f"{len(choices)} opção(ões) utilizável(is)."
                )
                self._set_state(MediaPanelState.READY)
            else:
                self._fail_locally("Nenhuma combinação de vídeo utilizável foi encontrada.")
            self.discovery_completed.emit(self._formats)
            return
        if not isinstance(value, (tuple, list)):
            self._fail(None, generation)
            return
        lines = tuple(str(line) for line in value)
        self.results.setPlainText("\n".join(lines))
        self.status_label.setText(
            "Lote concluído com resultados independentes."
            if kind == "batch"
            else "Operação de mídia concluída."
        )
        self._set_state(MediaPanelState.COMPLETED)
        self.generation_completed.emit(value)

    @Slot(object, int)
    def _fail(self, error: object, generation: int) -> None:
        if generation != self._generation or self.state is MediaPanelState.CANCELLING:
            return
        message = (
            error.user_message
            if isinstance(error, MediaError)
            else "Ocorreu uma falha interna durante a operação de mídia."
        )
        self.status_label.setText(message)
        self._set_state(MediaPanelState.FAILED)

    @Slot(int, int, str, int)
    def _progress(self, current: int, total: int, line: str, generation: int) -> None:
        if generation != self._generation or self.state is MediaPanelState.CANCELLING:
            return
        self.progress.setRange(0, total)
        self.progress.setValue(current)
        self.status_label.setText(f"Processando lote sequencial: {current}/{total}")
        self.results.appendPlainText(line)

    @Slot(str, str, int)
    def _confirm_transcode(self, title: str, warning: str, generation: int) -> None:
        worker = self._worker
        if generation != self._generation or worker is None:
            if worker is not None:
                worker.resolve_transcode(False)
            return
        answer = QMessageBox.warning(
            self,
            "Recodificação de vídeo necessária",
            f"{title}\n\n{warning}\n\nDeseja continuar?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        worker.resolve_transcode(answer == QMessageBox.StandardButton.Yes)

    @Slot()
    def _thread_done(self) -> None:
        sender = self.sender()
        if not isinstance(sender, QThread):
            return
        thread = sender
        generation = thread.property("mediaGeneration")
        thread.deleteLater()
        if self._thread is not thread:
            return
        was_cancelling = self.state is MediaPanelState.CANCELLING or generation != self._generation
        self._thread = None
        self._worker = None
        if was_cancelling:
            self.status_label.setText("Operação de mídia cancelada.")
            self._set_state(MediaPanelState.CANCELLED)
        else:
            self._apply_controls()
        self.shutdown_completed.emit()
        if self._close_after_shutdown:
            self._close_after_shutdown = False
            QTimer.singleShot(0, self.close)

    def _requested_outputs(self) -> tuple[bool, bool]:
        return self.video_checkbox.isChecked(), self.mp3_checkbox.isChecked()

    def _selected_choice(self) -> _PlanChoice | None:
        value = self.profile_combo.currentData()
        return value if isinstance(value, _PlanChoice) else None

    def _selected_request(self) -> VideoProfileRequest:
        value = self.profile_combo.currentData()
        if isinstance(value, _PlanChoice):
            return value.request
        if isinstance(value, VideoProfileRequest):
            return value
        return VideoProfileRequest(VideoProfile.COMPATIBILITY_MAX)

    def _reset_profile_defaults(self) -> None:
        self.profile_combo.clear()
        self.profile_combo.addItem(
            "Compatibilidade máxima — até 1080p (análise por item)",
            VideoProfileRequest(VideoProfile.COMPATIBILITY_MAX),
        )
        self.profile_combo.addItem(
            "Melhor qualidade disponível (análise por item)",
            VideoProfileRequest(VideoProfile.BEST_AVAILABLE),
        )
        self.profile_combo.setCurrentIndex(0)

    def _mp3_profile(self) -> MP3Profile:
        value = self.bitrate_combo.currentData()
        bitrate = value if isinstance(value, MP3Bitrate) else MP3Bitrate.KBPS_192
        return MP3Profile(bitrate=bitrate, embed_thumbnail=self.cover_checkbox.isChecked())

    def _fail_locally(self, message: str) -> None:
        self.status_label.setText(message)
        self._set_state(MediaPanelState.FAILED)

    def _is_running(self) -> bool:
        thread = self._thread
        return thread is not None and thread.isRunning()

    def _is_busy(self) -> bool:
        return self._is_running() or self._submission.running

    def _set_state(self, state: MediaPanelState) -> None:
        self.state = state
        if state is MediaPanelState.DISCOVERING:
            self.status_label.setText("Analisando formatos reais disponíveis…")
        elif state is MediaPanelState.PROCESSING:
            self.status_label.setText("Processando mídia…")
        elif state is MediaPanelState.BATCH:
            self.status_label.setText("Preparando lote sequencial…")
        elif state is MediaPanelState.CANCELLING:
            self.status_label.setText("Cancelando operação de mídia…")
        self._apply_controls()
        self.state_changed.emit(state)

    @Slot()
    def _apply_controls(self) -> None:
        running = self._is_busy()
        make_video, make_mp3 = self._requested_outputs()
        has_choice = self._selected_choice() is not None
        self.discover_button.setEnabled(
            not running and self._video is not None and self._discover is not None
        )
        self.profile_combo.setEnabled(not running and make_video)
        self.video_checkbox.setEnabled(not running)
        self.mp3_checkbox.setEnabled(not running)
        self.bitrate_combo.setEnabled(not running and make_mp3)
        self.cover_checkbox.setEnabled(not running and make_mp3)
        self.start_button.setEnabled(
            not running and self._video is not None and (make_mp3 or (make_video and has_choice))
        )
        self.batch_button.setEnabled(not running and (make_video or make_mp3))
        self.enqueue_button.setEnabled(
            not running
            and (self._enqueue_media is not None or self._enqueue_exact_media is not None)
            and self._video is not None
            and (make_mp3 or (make_video and has_choice))
        )
        self.enqueue_batch_button.setEnabled(
            not running and self._enqueue_media_batch is not None and (make_video or make_mp3)
        )
        self.cancel_button.setEnabled(running and self.state is not MediaPanelState.CANCELLING)
        self.new_button.setEnabled(not running)
        self.progress.setVisible(running)
        if running and self.state is not MediaPanelState.BATCH:
            self.progress.setRange(0, 0)
        self._update_warning()

    @Slot()
    def _update_warning(self) -> None:
        warnings: list[str] = []
        choice = self._selected_choice()
        if self.video_checkbox.isChecked() and choice is not None:
            warnings.extend(choice.plan.warnings)
        if (
            self.mp3_checkbox.isChecked()
            and self.bitrate_combo.currentData() is MP3Bitrate.KBPS_320
        ):
            warnings.append("Converter para 320 kbps não melhora uma fonte de qualidade inferior.")
        self.warning_label.setText("\n".join(warnings))
        self.warning_label.setVisible(bool(warnings))

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self.shutdown():
            self._close_after_shutdown = True
            event.ignore()
            return
        event.accept()
        super().closeEvent(event)


def _build_plan_choices(
    formats: Sequence[MediaFormat], plan_video: PlanVideoOperation
) -> tuple[_PlanChoice, ...]:
    requests = [
        VideoProfileRequest(VideoProfile.COMPATIBILITY_MAX),
        VideoProfileRequest(VideoProfile.BEST_AVAILABLE),
    ]
    requests.extend(
        VideoProfileRequest(VideoProfile.RESOLUTION, height)
        for height in sorted(
            {item.height for item in formats if item.has_video and item.height is not None},
            reverse=True,
        )
    )
    choices: list[_PlanChoice] = []
    for request in requests:
        try:
            plan = plan_video(formats, request)
        except MediaError:
            continue
        choices.append(_PlanChoice(request, plan, _format_plan_label(request, plan, formats)))
    return tuple(choices)


def _format_plan_label(
    request: VideoProfileRequest,
    plan: VideoOutputPlan,
    formats: Sequence[MediaFormat],
) -> str:
    prefix = {
        VideoProfile.COMPATIBILITY_MAX: "Compatibilidade máxima — até 1080p",
        VideoProfile.BEST_AVAILABLE: "Melhor qualidade disponível",
        VideoProfile.RESOLUTION: f"Resolução real — {plan.target_height}p",
    }[request.profile]
    source = next((item for item in formats if item.format_id == plan.video_format_id), None)
    details = [f"{plan.target_height}p"]
    if source is not None:
        if source.fps is not None:
            details.append(f"{source.fps:g} FPS")
        if source.video_codec:
            details.append(_friendly_codec(source.video_codec))
        if source.is_hdr:
            details.append(source.dynamic_range or "HDR")
    details.append(plan.output_container.upper())
    details.append(_format_size(plan))
    return f"{prefix} — {' • '.join(details)}"


def _friendly_codec(codec: str) -> str:
    normalized = codec.strip().lower()
    if normalized.startswith(("avc1", "avc3", "h264", "h.264")):
        return "H.264"
    if normalized.startswith(("vp09", "vp9")):
        return "VP9"
    if normalized.startswith(("av01", "av1")):
        return "AV1"
    if normalized.startswith(("hev1", "hvc1", "hevc", "h265", "h.265")):
        return "H.265"
    return codec


def _format_size(plan: VideoOutputPlan) -> str:
    size = plan.estimated_size_bytes
    if size is None:
        return "tamanho desconhecido"
    units = ("B", "KB", "MB", "GB", "TB")
    value = float(size)
    unit = units[0]
    for candidate in units:
        unit = candidate
        if value < 1024.0 or candidate == units[-1]:
            break
        value /= 1024.0
    rendered = f"{value:.1f} {unit}" if value < 100 else f"{value:.0f} {unit}"
    return f"{rendered} (exato)" if plan.estimated_size_is_exact else f"~{rendered} (estimado)"


def _metadata_from_video(value: VideoMetadata) -> MediaMetadata:
    return MediaMetadata(
        video_id=value.video_id,
        title=value.title,
        channel=value.channel,
        upload_date=value.upload_date,
        source_url=value.webpage_url,
        duration_seconds=value.duration_seconds,
        thumbnail_url=value.thumbnail_url,
    )


def _metadata_from_source(value: SourceItem) -> MediaMetadata:
    return MediaMetadata(
        video_id=value.video_id,
        title=value.title,
        upload_date=value.upload_date,
        source_url=value.url,
        duration_seconds=value.duration_seconds,
    )


def _run_video(
    operation: GenerateVideoOperation | None,
    metadata: MediaMetadata,
    plan: VideoOutputPlan,
    transcode_confirmed: bool,
) -> str:
    if operation is None:
        return "vídeo indisponível"
    try:
        result = operation(metadata, plan, transcode_confirmed)
    except MediaError as exc:
        return f"vídeo: {exc.user_message}"
    return f"vídeo: {_format_result(result)}"


def _run_mp3(
    operation: GenerateMP3Operation | None,
    metadata: MediaMetadata,
    profile: MP3Profile | None,
) -> str:
    if operation is None or profile is None:
        return "MP3 indisponível"
    try:
        result = operation(metadata, profile)
    except MediaError as exc:
        return f"MP3: {exc.user_message}"
    return f"MP3: {_format_result(result)}"


def _format_result(value: object) -> str:
    error = getattr(value, "error", None)
    if isinstance(error, MediaError):
        return error.user_message
    for attribute in ("relative_path", "path", "final_path", "output_path"):
        path = getattr(value, attribute, None)
        if path is not None:
            return str(path)
    return str(value)

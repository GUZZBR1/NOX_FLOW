"""Unified Legenda/Vídeo/Áudio output chooser.

Replaces the previous, wholly separate "Legendas" and "Vídeo e MP3" tabs
with one composed widget: independent Legenda/Vídeo/Áudio checkboxes (plus a
"Tudo" shortcut that checks all three), the relevant configuration revealed
inline for whichever is checked, and a single "Adicionar à fila" action that
enqueues everything selected together. It is embedded both inside
``VideoAnalysisPanel`` (single video) and inside ``SourceAnalysisPanel``
(playlist/channel selection); which mode applies is inferred from whether a
non-empty ``selected_items`` sequence is available at enqueue time, exactly
like the panels it replaces used to decide between their own individual and
batch actions.

The heavy lifting — discovery workers, state machines, generation counters —
stays inside the reused ``TranscriptPanel``/``MediaPanel`` instances this
widget composes; this module only adds the unified checkboxes and the
combined enqueue path on top.
"""

from __future__ import annotations

import logging
from collections.abc import Callable, Sequence

from PySide6.QtCore import QTimer, Signal, Slot
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from noxflow.application.review_intent import (
    ReviewIntent,
    TranscriptOutput,
    individual_combined_intent,
)
from noxflow.application.transcripts import BatchTranscriptPolicy
from noxflow.config.models import AppConfig
from noxflow.domain.media import MediaFormat, MP3Profile, VideoOutputPlan, VideoProfileRequest
from noxflow.domain.source import SourceItem
from noxflow.domain.video import VideoMetadata
from noxflow.presentation.async_action import AsyncAction
from noxflow.presentation.media_panel import (
    DiscoverFormatsOperation,
    EnqueueMediaBatchOperation,
    MediaPanel,
    PlanVideoOperation,
)
from noxflow.presentation.review_dialog import confirm_review
from noxflow.presentation.transcript_panel import (
    DiscoverOperation,
    EnqueueTranscriptBatchOperation,
    TranscriptPanel,
)

_LOG = logging.getLogger(__name__)

SelectedItemsProvider = Callable[[], Sequence[SourceItem]]
EnqueueReviewOperation = Callable[[ReviewIntent], object]


class OutputSelector(QWidget):
    """Legenda/Vídeo/Áudio/Tudo checkboxes, inline config, and one enqueue action."""

    shutdown_completed = Signal()

    def __init__(
        self,
        *,
        transcript_discover: DiscoverOperation | None = None,
        transcript_cancel: Callable[[], None] | None = None,
        transcript_prepare: Callable[[], None] | None = None,
        media_discover_formats: DiscoverFormatsOperation | None = None,
        media_plan_video: PlanVideoOperation | None = None,
        media_cancel: Callable[[], None] | None = None,
        media_prepare: Callable[[], None] | None = None,
        selected_items: SelectedItemsProvider | None = None,
        enqueue_transcript_batch: EnqueueTranscriptBatchOperation | None = None,
        enqueue_media_batch: EnqueueMediaBatchOperation | None = None,
        enqueue_review: EnqueueReviewOperation | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("outputSelector")
        # Without an explicit vertical policy, a bare QWidget has an unbounded
        # maximum height, so hosting it inside a panel stretched to fill a tab
        # page would let it soak up all the leftover space as blank padding.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self._selected_items = selected_items or (lambda: ())
        self._enqueue_transcript_batch = enqueue_transcript_batch
        self._enqueue_media_batch = enqueue_media_batch
        self._enqueue_review = enqueue_review
        self._syncing_all = False
        self._close_after_shutdown = False
        self._submission = AsyncAction(self)
        self._submission_expected_count = 1

        self.transcript_panel = TranscriptPanel(
            discover=transcript_discover,
            cancel=transcript_cancel,
            prepare=transcript_prepare,
            selected_items=selected_items,
        )
        self.media_panel = MediaPanel(
            discover_formats=media_discover_formats,
            plan_video=media_plan_video,
            cancel=media_cancel,
            prepare=media_prepare,
            selected_items=selected_items,
        )
        for widget in (
            self.transcript_panel.video_label,
            self.transcript_panel.enqueue_button,
            self.transcript_panel.new_button,
            self.transcript_panel.results,
        ):
            widget.hide()
        for widget in (
            self.media_panel.video_label,
            self.media_panel.enqueue_button,
            self.media_panel.new_button,
            self.media_panel.results,
        ):
            widget.hide()

        # The Vídeo/Áudio checkboxes *are* the media panel's own output
        # toggles, relocated into the unified checkbox row: their existing
        # enable/disable wiring for the quality and MP3 controls keeps
        # working unchanged, so there is nothing to resync.
        _relocate_field(self.media_panel, self.media_panel.video_checkbox)
        _relocate_field(self.media_panel, self.media_panel.mp3_checkbox)
        self.media_panel.video_checkbox.setText("Vídeo")
        self.media_panel.mp3_checkbox.setText("Áudio")
        self.media_panel.video_checkbox.setChecked(False)

        self.all_checkbox = QCheckBox("Tudo")
        self.all_checkbox.setObjectName("outputAll")
        self.all_checkbox.setAccessibleName("Selecionar legenda, vídeo e áudio")
        self.subtitle_checkbox = QCheckBox("Legenda")
        self.subtitle_checkbox.setObjectName("outputSubtitle")
        self.subtitle_checkbox.setAccessibleName("Incluir legenda na fila")
        self.subtitle_checkbox.setEnabled(transcript_discover is not None)
        self.video_checkbox = self.media_panel.video_checkbox
        self.audio_checkbox = self.media_panel.mp3_checkbox

        checkbox_row = QHBoxLayout()
        checkbox_row.setSpacing(20)
        for checkbox in (
            self.all_checkbox,
            self.subtitle_checkbox,
            self.video_checkbox,
            self.audio_checkbox,
        ):
            checkbox_row.addWidget(checkbox)
        checkbox_row.addStretch(1)

        self.subtitle_group = QFrame()
        self.subtitle_group.setObjectName("outputSubtitleGroup")
        subtitle_layout = QVBoxLayout(self.subtitle_group)
        subtitle_layout.setContentsMargins(0, 0, 0, 0)
        subtitle_layout.addWidget(self.transcript_panel)

        self.media_group = QFrame()
        self.media_group.setObjectName("outputMediaGroup")
        media_layout = QVBoxLayout(self.media_group)
        media_layout.setContentsMargins(0, 0, 0, 0)
        media_layout.addWidget(self.media_panel)

        self.enqueue_button = QPushButton("Adicionar à fila")
        self.enqueue_button.setObjectName("enqueueOutputs")
        self.enqueue_button.setAccessibleName("Adicionar saídas selecionadas à fila")
        self.enqueue_button.setProperty("primary", True)
        self.status_label = QLabel("Escolha ao menos uma saída para adicionar à fila.")
        self.status_label.setObjectName("outputStatus")
        self.status_label.setWordWrap(True)
        self.progress = QProgressBar()
        self.progress.setObjectName("outputProgress")
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)

        self.picker_label = QLabel("O que você quer baixar?")
        self.picker_label.setObjectName("outputPickerLabel")
        self.picker_label.setProperty("role", "sectionLabel")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 12, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(self.picker_label)
        layout.addLayout(checkbox_row)
        layout.addWidget(self.subtitle_group)
        layout.addWidget(self.media_group)
        layout.addWidget(self.enqueue_button)
        layout.addWidget(self.status_label)
        layout.addWidget(self.progress)

        self.all_checkbox.toggled.connect(self._on_all_toggled)
        self.subtitle_checkbox.toggled.connect(self._on_subtitle_toggled)
        self.video_checkbox.toggled.connect(self._on_child_toggled)
        self.audio_checkbox.toggled.connect(self._on_child_toggled)
        self.enqueue_button.clicked.connect(self.enqueue_current)
        self._submission.completed.connect(self._submission_completed)
        self._submission.failed.connect(self._submission_failed)
        self._submission.finished.connect(self._submission_finished)

        self._on_subtitle_toggled(False)
        self._on_child_toggled(False)
        self._refresh_enqueue_state()

    # ------------------------------------------------------------------
    # Video context (single-video flow)
    # ------------------------------------------------------------------

    @Slot(object)
    def set_video(self, metadata: object) -> None:
        if not isinstance(metadata, VideoMetadata):
            return
        self.transcript_panel.set_video(metadata)
        self.media_panel.set_video(metadata)
        self.status_label.setText("Vídeo pronto. Escolha as saídas desejadas.")
        self._refresh_enqueue_state()

    def apply_defaults(self, config: AppConfig) -> bool:
        transcript_ok = self.transcript_panel.apply_defaults(config)
        media_ok = self.media_panel.apply_defaults(config)
        return transcript_ok and media_ok

    def refresh_actions(self) -> None:
        self.transcript_panel.refresh_actions()
        self.media_panel.refresh_actions()
        self._refresh_enqueue_state()

    def is_busy(self) -> bool:
        return (
            self._submission.running
            or self.transcript_panel.is_busy()
            or self.media_panel.is_busy()
        )

    def shutdown(self) -> bool:
        submission_done = self._submission.shutdown()
        transcript_done = self.transcript_panel.shutdown()
        media_done = self.media_panel.shutdown()
        return submission_done and transcript_done and media_done

    def closeEvent(self, event: QCloseEvent) -> None:
        if not self.shutdown():
            self._close_after_shutdown = True
            event.ignore()
            return
        event.accept()
        super().closeEvent(event)

    # ------------------------------------------------------------------
    # Checkbox synchronization: "Tudo" is a check-all-three shortcut
    # ------------------------------------------------------------------

    @Slot(bool)
    def _on_all_toggled(self, checked: bool) -> None:
        if self._syncing_all:
            return
        self._syncing_all = True
        try:
            self.subtitle_checkbox.setChecked(checked)
            self.video_checkbox.setChecked(checked)
            self.audio_checkbox.setChecked(checked)
        finally:
            self._syncing_all = False
        self._refresh_enqueue_state()

    @Slot(bool)
    def _on_subtitle_toggled(self, checked: bool) -> None:
        self.subtitle_group.setVisible(checked)
        self._sync_all_checkbox()
        self._refresh_enqueue_state()

    @Slot(bool)
    def _on_child_toggled(self, _checked: bool) -> None:
        self.media_group.setVisible(
            self.video_checkbox.isChecked() or self.audio_checkbox.isChecked()
        )
        self._sync_all_checkbox()
        self._refresh_enqueue_state()

    def _sync_all_checkbox(self) -> None:
        if self._syncing_all:
            return
        self._syncing_all = True
        try:
            self.all_checkbox.setChecked(
                self.subtitle_checkbox.isChecked()
                and self.video_checkbox.isChecked()
                and self.audio_checkbox.isChecked()
            )
        finally:
            self._syncing_all = False

    # ------------------------------------------------------------------
    # Combined enqueue
    # ------------------------------------------------------------------

    @Slot()
    def enqueue_current(self) -> None:
        if self.is_busy():
            return
        items = tuple(self._selected_items())
        if items:
            self._enqueue_selected(items)
        else:
            self._enqueue_individual()

    def _enqueue_individual(self) -> None:
        metadata = self.media_panel.metadata
        if metadata is None or self._enqueue_review is None:
            self._fail_locally("Analise um vídeo antes de adicionar à fila.")
            return
        want_subtitle = self.subtitle_checkbox.isChecked()
        want_video = self.video_checkbox.isChecked()
        want_audio = self.audio_checkbox.isChecked()
        if not (want_subtitle or want_video or want_audio):
            self._fail_locally("Escolha ao menos uma saída: legenda, vídeo ou áudio.")
            return

        transcript_outputs: tuple[TranscriptOutput, ...] = ()
        if want_subtitle:
            choice = self.transcript_panel.current_subtitle_choice()
            if choice is None:
                self._fail_locally("Escolha uma legenda e um formato de saída.")
                return
            track, output_format = choice
            transcript_outputs = (TranscriptOutput(track, (output_format,)),)

        video_plan: VideoOutputPlan | None = None
        video_formats: tuple[MediaFormat, ...] = ()
        if want_video:
            video_plan = self.media_panel.current_video_plan()
            if video_plan is None:
                self._fail_locally("Analise os formatos e escolha uma qualidade real de vídeo.")
                return
            video_formats = self.media_panel.real_formats

        mp3_profile: MP3Profile | None = (
            self.media_panel.current_mp3_profile() if want_audio else None
        )

        if (
            video_plan is not None
            and video_plan.needs_video_transcode
            and not self._confirm_transcode()
        ):
            return

        lines = self._review_lines(
            want_subtitle=want_subtitle,
            want_video=want_video,
            want_audio=want_audio,
            video_plan=video_plan,
            mp3_profile=mp3_profile,
        )
        if not confirm_review(self, lines, intro=metadata.title):
            return

        intent = individual_combined_intent(
            metadata,
            video_plan=video_plan,
            video_formats=video_formats,
            mp3_profile=mp3_profile,
            transcode_confirmed=video_plan is not None and video_plan.needs_video_transcode,
            transcript_outputs=transcript_outputs,
        )
        enqueue_review = self._enqueue_review

        def submit() -> object:
            return enqueue_review(intent)

        self.status_label.setText("Adicionando o Job à fila…")
        self._submission_expected_count = 1
        self._submission.start(submit)
        self._refresh_enqueue_state()

    def _enqueue_selected(self, items: tuple[SourceItem, ...]) -> None:
        want_subtitle = self.subtitle_checkbox.isChecked()
        want_video = self.video_checkbox.isChecked()
        want_audio = self.audio_checkbox.isChecked()
        if not (want_subtitle or want_video or want_audio):
            self._fail_locally("Escolha ao menos uma saída: legenda, vídeo ou áudio.")
            return

        policy: BatchTranscriptPolicy | None = None
        if want_subtitle:
            if self._enqueue_transcript_batch is None:
                self._fail_locally("Adição de legendas em lote não está disponível.")
                return
            policy = self.transcript_panel.current_batch_policy()
            if policy is None:
                self._fail_locally("Escolha formato e política de faixa válidos para a legenda.")
                return

        request: VideoProfileRequest | None = None
        mp3_profile: MP3Profile | None = None
        if want_video or want_audio:
            if self._enqueue_media_batch is None:
                self._fail_locally("Adição de vídeo/áudio em lote não está disponível.")
                return
            request = self.media_panel.current_video_request() if want_video else None
            mp3_profile = self.media_panel.current_mp3_profile() if want_audio else None

        if want_video and not self._confirm_transcode():
            return

        lines = self._review_lines(
            want_subtitle=want_subtitle,
            want_video=want_video,
            want_audio=want_audio,
            video_plan=None,
            mp3_profile=mp3_profile,
            batch_policy=policy,
        )
        if not confirm_review(self, lines, intro=f"{len(items)} vídeo(s) selecionado(s)"):
            return

        enqueue_transcript_batch = self._enqueue_transcript_batch
        enqueue_media_batch = self._enqueue_media_batch

        def submit() -> object:
            results: list[object] = []
            if want_subtitle:
                assert enqueue_transcript_batch is not None and policy is not None
                results.append(enqueue_transcript_batch(items, policy))
            if want_video or want_audio:
                assert enqueue_media_batch is not None
                results.append(enqueue_media_batch(items, request, mp3_profile, True))
            return tuple(results)

        self.status_label.setText(
            f"Adição assíncrona de {len(items)} Job(s) iniciada; acompanhe na aba Fila."
        )
        self._submission_expected_count = len(items)
        self._submission.start(submit)
        self._refresh_enqueue_state()

    def _confirm_transcode(self) -> bool:
        answer = QMessageBox.warning(
            self,
            "Possível recodificação de vídeo",
            "O plano de um ou mais vídeos pode exigir recodificação, com maior uso "
            "de CPU/tempo e possível perda de qualidade. Adicionar à fila?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return answer == QMessageBox.StandardButton.Yes

    def _review_lines(
        self,
        *,
        want_subtitle: bool,
        want_video: bool,
        want_audio: bool,
        video_plan: VideoOutputPlan | None,
        mp3_profile: MP3Profile | None,
        batch_policy: BatchTranscriptPolicy | None = None,
    ) -> list[tuple[str, str]]:
        lines: list[tuple[str, str]] = []
        if want_subtitle:
            if batch_policy is not None:
                lines.append(("Legenda", self.transcript_panel.batch_track_policy.currentText()))
                lines.append(("Idioma", self.transcript_panel.language_combo.currentText()))
            lines.append(("Formato da legenda", self.transcript_panel.format_combo.currentText()))
        if want_video:
            quality = (
                f"{video_plan.target_height}p"
                if video_plan is not None
                else self.media_panel.profile_combo.currentText()
            )
            lines.append(("Vídeo", quality))
        if want_audio and mp3_profile is not None:
            detail = f"{int(mp3_profile.bitrate)} kbps"
            if mp3_profile.embed_thumbnail:
                detail += " · com capa"
            lines.append(("Áudio", detail))
        return lines

    def _fail_locally(self, message: str) -> None:
        self.status_label.setText(message)

    def _refresh_enqueue_state(self) -> None:
        busy = self.is_busy()
        any_checked = (
            self.subtitle_checkbox.isChecked()
            or self.video_checkbox.isChecked()
            or self.audio_checkbox.isChecked()
        )
        items = tuple(self._selected_items())
        if items:
            self.enqueue_button.setText(
                f"Adicionar {len(items)} itens à fila" if len(items) > 1 else "Adicionar à fila"
            )
            can_submit = any_checked and (
                (self.subtitle_checkbox.isChecked() and self._enqueue_transcript_batch is not None)
                or (
                    (self.video_checkbox.isChecked() or self.audio_checkbox.isChecked())
                    and self._enqueue_media_batch is not None
                )
            )
        else:
            self.enqueue_button.setText("Adicionar à fila")
            can_submit = (
                any_checked
                and self.media_panel.metadata is not None
                and self._enqueue_review is not None
            )
        self.enqueue_button.setEnabled(not busy and can_submit)
        self.progress.setVisible(busy)

    @Slot(object)
    def _submission_completed(self, value: object) -> None:
        count = len(value) if isinstance(value, tuple) else self._submission_expected_count
        self.status_label.setText(f"{count} Job(s) persistido(s) e adicionado(s) à fila.")

    @Slot(str)
    def _submission_failed(self, _message: str) -> None:
        _LOG.warning("Falha assíncrona ao adicionar saídas combinadas à fila")
        self._fail_locally(
            "Não foi possível concluir a adição. Alguns Jobs podem ter sido adicionados; "
            "confira Downloads."
        )

    @Slot()
    def _submission_finished(self) -> None:
        self._refresh_enqueue_state()
        self.shutdown_completed.emit()
        if self._close_after_shutdown:
            self._close_after_shutdown = False
            QTimer.singleShot(0, self.close)


def _relocate_field(panel: MediaPanel, field: QWidget) -> None:
    """Move ``field`` out of ``panel``'s own form so a caller can re-house it.

    ``QFormLayout.takeRow`` removes the row without deleting either widget;
    the label is discarded (the field keeps its own descriptive text once
    relocated) and the field is left parentless for the caller to re-add to
    another layout, which reparents it.
    """
    result = panel.form.takeRow(field)
    label_item = result.labelItem
    if label_item is not None:
        label_widget = label_item.widget()
        if label_widget is not None:
            label_widget.deleteLater()

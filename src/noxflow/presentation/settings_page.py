"""User-facing page for validated, persistent product defaults."""

from __future__ import annotations

from dataclasses import replace
from enum import Enum
from pathlib import Path

from PySide6.QtCore import QObject, QThread, Signal, Slot
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from noxflow.application.settings import SettingsService
from noxflow.config.models import AppConfig, LogLevel
from noxflow.domain.errors import ConfigurationError
from noxflow.domain.media import MP3Bitrate, VideoProfile
from noxflow.domain.transcript import TrackType, TranscriptFormat
from noxflow.presentation.theme import icon as themed_icon


class _SettingsSaveWorker(QObject):
    completed = Signal(object)
    failed = Signal(str)
    finished = Signal()

    def __init__(self, service: SettingsService, config: AppConfig) -> None:
        super().__init__()
        self._service = service
        self._config = config

    @Slot()
    def run(self) -> None:
        try:
            self.completed.emit(self._service.save(self._config))
        except (ConfigurationError, ValueError) as error:
            self.failed.emit(str(error))
        finally:
            self.finished.emit()


class SettingsPage(QWidget):
    settings_saved = Signal(object)
    shutdown_completed = Signal()

    def __init__(self, service: SettingsService, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("settingsPage")
        self._service = service
        self._config = AppConfig()
        self._thread: QThread | None = None
        self._worker: _SettingsSaveWorker | None = None

        description = QLabel(
            "Defaults agilizam o preenchimento, mas cada operação continua exibindo suas escolhas."
        )
        description.setWordWrap(True)
        description.setProperty("role", "muted")

        self.destination_input = QLineEdit()
        self.destination_input.setObjectName("settingsDestination")
        self.destination_button = QPushButton("Escolher pasta…")
        self.destination_button.setObjectName("chooseSettingsDestination")
        self.destination_button.setIcon(themed_icon("ri.folder-open-line"))
        destination_row = QHBoxLayout()
        destination_row.addWidget(self.destination_input, 1)
        destination_row.addWidget(self.destination_button)

        self.concurrency = QSpinBox()
        self.concurrency.setObjectName("settingsConcurrency")
        self.concurrency.setRange(1, 4)

        self.video_profile = QComboBox()
        self.video_profile.setObjectName("settingsVideoProfile")
        self.video_profile.addItem("Maior compatibilidade", VideoProfile.COMPATIBILITY_MAX)
        self.video_profile.addItem("Melhor disponível", VideoProfile.BEST_AVAILABLE)

        self.audio_bitrate = QComboBox()
        self.audio_bitrate.setObjectName("settingsAudioBitrate")
        for bitrate in MP3Bitrate:
            self.audio_bitrate.addItem(f"{int(bitrate)} kbps", bitrate)
        self.embed_thumbnail = QCheckBox("Incorporar miniatura no MP3")
        self.embed_thumbnail.setObjectName("settingsEmbedThumbnail")

        self.transcript_format = QComboBox()
        self.transcript_format.setObjectName("settingsTranscriptFormat")
        for output_format in TranscriptFormat:
            self.transcript_format.addItem(output_format.value.upper(), output_format)
        self.subtitle_language = QLineEdit()
        self.subtitle_language.setObjectName("settingsSubtitleLanguage")
        self.subtitle_language.setPlaceholderText("ex.: pt, pt-BR, en")
        self.subtitle_track_type = QComboBox()
        self.subtitle_track_type.setObjectName("settingsSubtitleTrackType")
        self.subtitle_track_type.addItem("Manual", TrackType.MANUAL)
        self.subtitle_track_type.addItem("Automática", TrackType.AUTOMATIC)
        self.subtitle_fallback = QCheckBox("Aceitar o outro tipo quando o preferido não existir")
        self.subtitle_fallback.setObjectName("settingsSubtitleFallback")

        self.log_level = QComboBox()
        self.log_level.setObjectName("settingsLogLevel")
        for level in LogLevel:
            self.log_level.addItem(level.value, level)

        for widget, name in (
            (self.destination_input, "Pasta de destino"),
            (self.concurrency, "Downloads simultâneos"),
            (self.video_profile, "Qualidade de vídeo padrão"),
            (self.audio_bitrate, "Qualidade MP3 padrão"),
            (self.transcript_format, "Formato de legenda padrão"),
            (self.subtitle_language, "Idioma de legenda preferido"),
            (self.subtitle_track_type, "Tipo de legenda preferido"),
            (self.log_level, "Nível de log"),
        ):
            widget.setAccessibleName(name)

        downloads_form = _responsive_form()
        downloads_form.addRow("Pasta de destino", destination_row)
        downloads_form.addRow("Downloads simultâneos", self.concurrency)

        media_form = _responsive_form()
        media_form.addRow("Qualidade de vídeo padrão", self.video_profile)
        media_form.addRow("Qualidade MP3 padrão", self.audio_bitrate)
        media_form.addRow("", self.embed_thumbnail)

        subtitles_form = _responsive_form()
        subtitles_form.addRow("Formato de legenda padrão", self.transcript_format)
        subtitles_form.addRow("Idioma de legenda preferido", self.subtitle_language)
        subtitles_form.addRow("Tipo de legenda preferido", self.subtitle_track_type)
        subtitles_form.addRow("", self.subtitle_fallback)

        app_form = _responsive_form()
        app_form.addRow("Nível de log", self.log_level)

        self.status_label = QLabel()
        self.status_label.setObjectName("settingsStatus")
        self.status_label.setWordWrap(True)
        self.save_button = QPushButton("Salvar configurações")
        self.save_button.setObjectName("saveSettings")
        self.save_button.setProperty("primary", True)
        self.save_button.setIcon(themed_icon("ri.save-3-line", on_accent=True))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addWidget(description)
        layout.addWidget(_settings_group("Downloads e fila", downloads_form))
        layout.addWidget(_settings_group("Mídia", media_form))
        layout.addWidget(_settings_group("Legendas", subtitles_form))
        layout.addWidget(_settings_group("Aplicativo", app_form))
        layout.addWidget(self.status_label)
        layout.addWidget(self.save_button)
        layout.addStretch()

        self.destination_button.clicked.connect(self.choose_destination)
        self.save_button.clicked.connect(self.save)
        self.reload()

    @property
    def current_config(self) -> AppConfig:
        return self._config

    @Slot()
    def reload(self) -> None:
        try:
            self._config = self._service.load()
        except ConfigurationError as error:
            self.status_label.setText(str(error))
            self.save_button.setEnabled(False)
            return
        self.save_button.setEnabled(True)
        self.destination_input.setText(str(self._service.effective_destination(self._config)))
        self.concurrency.setValue(self._config.queue_concurrency)
        _select(self.video_profile, self._config.default_video_profile)
        _select(self.audio_bitrate, self._config.default_mp3_bitrate)
        self.embed_thumbnail.setChecked(self._config.default_embed_thumbnail)
        _select(self.transcript_format, self._config.default_transcript_format)
        self.subtitle_language.setText(self._config.default_subtitle_language)
        _select(self.subtitle_track_type, self._config.default_subtitle_track_type)
        self.subtitle_fallback.setChecked(self._config.allow_subtitle_type_fallback)
        _select(self.log_level, self._config.log_level)
        self.status_label.setText("Configurações carregadas.")

    @Slot()
    def choose_destination(self) -> None:
        selected = QFileDialog.getExistingDirectory(
            self,
            "Escolher pasta de destino",
            self.destination_input.text(),
            QFileDialog.Option.ShowDirsOnly,
        )
        if selected:
            self.destination_input.setText(selected)

    @Slot()
    def save(self) -> None:
        if self._thread is not None:
            return
        try:
            config = replace(
                self._config,
                destination=Path(self.destination_input.text().strip()),
                queue_concurrency=self.concurrency.value(),
                default_video_profile=_required(self.video_profile, VideoProfile),
                default_mp3_bitrate=_required(self.audio_bitrate, MP3Bitrate),
                default_embed_thumbnail=self.embed_thumbnail.isChecked(),
                default_transcript_format=_required(self.transcript_format, TranscriptFormat),
                default_subtitle_language=self.subtitle_language.text(),
                default_subtitle_track_type=_required(self.subtitle_track_type, TrackType),
                allow_subtitle_type_fallback=self.subtitle_fallback.isChecked(),
                log_level=_required(self.log_level, LogLevel),
            )
        except ValueError as error:
            self.status_label.setText(str(error))
            return
        self.status_label.setText("Validando e salvando configurações…")
        self.save_button.setEnabled(False)
        thread = QThread(self)
        worker = _SettingsSaveWorker(self._service, config)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.completed.connect(self._save_completed)
        worker.failed.connect(self._save_failed)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(self._save_finished)
        self._thread = thread
        self._worker = worker
        thread.start()

    @Slot(object)
    def _save_completed(self, value: object) -> None:
        if not isinstance(value, AppConfig):
            self._save_failed("A configuração salva é inválida.")
            return
        self._config = value
        self.status_label.setText("Configurações salvas. Um novo destino vale após reiniciar.")
        self.settings_saved.emit(value)

    @Slot(str)
    def _save_failed(self, message: str) -> None:
        self.status_label.setText(message)

    @Slot()
    def _save_finished(self) -> None:
        thread = self._thread
        self._thread = None
        self._worker = None
        self.save_button.setEnabled(True)
        if thread is not None:
            thread.deleteLater()
        self.shutdown_completed.emit()

    def shutdown(self, timeout_ms: int = 6_000) -> bool:
        del timeout_ms
        thread = self._thread
        if thread is None or not thread.isRunning():
            return True
        thread.requestInterruption()
        thread.quit()
        return False


def _select(combo: QComboBox, value: object) -> None:
    index = combo.findData(value)
    if index >= 0:
        combo.setCurrentIndex(index)


def _responsive_form() -> QFormLayout:
    form = QFormLayout()
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    form.setHorizontalSpacing(16)
    form.setVerticalSpacing(8)
    return form


def _settings_group(title: str, form: QFormLayout) -> QGroupBox:
    group = QGroupBox(title)
    group.setLayout(form)
    return group


def _required[T: Enum](combo: QComboBox, expected: type[T]) -> T:
    value = combo.currentData()
    if isinstance(value, expected):
        return value
    try:
        return expected(value)
    except (TypeError, ValueError):
        raise ValueError("Uma preferência selecionada é inválida.") from None

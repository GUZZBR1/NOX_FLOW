from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QCloseEvent, QKeySequence, QShortcut, QShowEvent
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from noxflow import __version__
from noxflow.application.queue_view import QueueUiFacade
from noxflow.application.settings import SettingsService
from noxflow.application.source_analysis import SourceAnalysis
from noxflow.application.transcripts import TranscriptService
from noxflow.domain.diagnostics import DiagnosticReport
from noxflow.domain.selection import SelectionModel
from noxflow.domain.source import SourceKind
from noxflow.domain.video import VideoMetadata
from noxflow.ports.history import HistoryUiFacade
from noxflow.presentation.diagnostic_dialog import DiagnosticDialog
from noxflow.presentation.diagnostics_page import DiagnosticsPage
from noxflow.presentation.history_page import HistoryPageWidget
from noxflow.presentation.home_page import HomePage
from noxflow.presentation.media_panel import (
    DiscoverFormatsOperation,
    EnqueueExactMediaOperation,
    EnqueueMediaBatchOperation,
    EnqueueMediaOperation,
    GenerateMP3Operation,
    GenerateVideoOperation,
    MediaPanel,
    PlanVideoOperation,
)
from noxflow.presentation.queue_panel import QueuePanel
from noxflow.presentation.settings_page import SettingsPage
from noxflow.presentation.source_analysis import SourceAnalysisPanel
from noxflow.presentation.transcript_panel import (
    EnqueueTranscriptBatchOperation,
    EnqueueTranscriptOperation,
    TranscriptPanel,
)
from noxflow.presentation.video_analysis import VideoAnalysisPanel


class MainWindow(QMainWindow):
    def __init__(
        self,
        diagnostic_operation: Callable[[], DiagnosticReport],
        cancel_diagnostic: Callable[[], None],
        prepare_diagnostic: Callable[[], None] = lambda: None,
        video_analysis_operation: Callable[[str], VideoMetadata] | None = None,
        cancel_video_analysis: Callable[[], None] | None = None,
        prepare_video_analysis: Callable[[], None] = lambda: None,
        source_analysis: SourceAnalysis | None = None,
        selection_model: SelectionModel | None = None,
        transcripts: TranscriptService | None = None,
        *,
        media_discover_formats: DiscoverFormatsOperation | None = None,
        media_plan_video: PlanVideoOperation | None = None,
        media_generate_video: GenerateVideoOperation | None = None,
        media_generate_mp3: GenerateMP3Operation | None = None,
        media_cancel: Callable[[], None] | None = None,
        media_prepare: Callable[[], None] | None = None,
        queue: QueueUiFacade | None = None,
        enqueue_media: EnqueueMediaOperation | None = None,
        enqueue_exact_media: EnqueueExactMediaOperation | None = None,
        enqueue_media_batch: EnqueueMediaBatchOperation | None = None,
        enqueue_transcript: EnqueueTranscriptOperation | None = None,
        enqueue_transcript_batch: EnqueueTranscriptBatchOperation | None = None,
        history: HistoryUiFacade | None = None,
        settings: SettingsService | None = None,
        recent_logs: Callable[[], str] = lambda: "Nenhum log recente disponível.",
        open_logs: Callable[[], None] | None = None,
    ) -> None:
        super().__init__()
        self._diagnostic_operation = diagnostic_operation
        self._cancel_diagnostic = cancel_diagnostic
        self._prepare_diagnostic = prepare_diagnostic
        self._dialog: DiagnosticDialog | None = None
        self._close_after_video = False
        self._close_after_source = False
        self._close_after_transcript = False
        self._close_after_media = False
        self.setWindowTitle(f"NoxFlow {__version__}")
        self.resize(1120, 720)
        self.setMinimumSize(560, 360)

        self.pages = QStackedWidget()
        self.pages.setObjectName("productPages")
        self.results_tabs = QTabWidget()
        self.results_tabs.setObjectName("resultTabs")

        # ----- Video (M2) -----
        self.video_analysis = VideoAnalysisPanel(
            video_analysis_operation,
            cancel_video_analysis,
            prepare_video_analysis,
            self,
        )
        self.video_analysis.setAccessibleName("Resultado do vídeo individual")
        self.results_tabs.addTab(self.video_analysis, "Vídeo individual")
        self.video_analysis.shutdown_completed.connect(self._resume_close)
        self.video_analysis.url_input.textChanged.connect(
            lambda value: self._reveal_legacy_panel(self.video_analysis, value)
        )

        # ----- Source (M3) -----
        if source_analysis is not None and selection_model is not None:
            self.source_analysis: SourceAnalysisPanel | None = SourceAnalysisPanel(
                source_analysis, selection_model, parent=self
            )
            self.source_analysis.setAccessibleName("Itens encontrados")
            self.results_tabs.addTab(self.source_analysis, "Itens encontrados")
            self.source_analysis.shutdown_completed.connect(self._resume_close)
            self.source_analysis.url_input.textChanged.connect(
                lambda value: self._reveal_legacy_panel(self.source_analysis, value)
            )
        else:
            self.source_analysis = None

        # ----- Existing YouTube transcripts (M4) -----
        if transcripts is not None:
            self.transcript_panel: TranscriptPanel | None = TranscriptPanel(
                discover=lambda video_id, title: transcripts.discover(video_id, title).tracks,
                generate=lambda _video_id, title, track, output_format: transcripts.generate(
                    track, title, output_format
                ),
                generate_batch=lambda videos, policy, on_result: transcripts.generate_batch(
                    videos,
                    policy,
                    on_result=on_result,
                ),
                cancel=transcripts.cancel,
                prepare=transcripts.prepare,
                selected_items=(
                    self.source_analysis.selected_items
                    if self.source_analysis is not None
                    else lambda: ()
                ),
                enqueue_transcript=enqueue_transcript,
                enqueue_transcript_batch=enqueue_transcript_batch,
                parent=self,
            )
            self.results_tabs.addTab(self.transcript_panel, "Legendas")
            self.video_analysis.analysis_completed.connect(self.transcript_panel.set_video)
            self.transcript_panel.shutdown_completed.connect(self._resume_close)
        else:
            self.transcript_panel = None

        # ----- On-demand video and MP3 generation (M5) -----
        if media_discover_formats is not None and media_plan_video is not None:
            self.media_panel: MediaPanel | None = MediaPanel(
                discover_formats=media_discover_formats,
                plan_video=media_plan_video,
                generate_video=media_generate_video,
                generate_mp3=media_generate_mp3,
                cancel=media_cancel,
                prepare=media_prepare,
                selected_items=(
                    self.source_analysis.selected_items
                    if self.source_analysis is not None
                    else lambda: ()
                ),
                enqueue_media=enqueue_media,
                enqueue_exact_media=enqueue_exact_media,
                enqueue_media_batch=enqueue_media_batch,
                parent=self,
            )
            self.results_tabs.addTab(self.media_panel, "Vídeo e MP3")
            self.video_analysis.analysis_completed.connect(self.media_panel.set_video)
            self.media_panel.shutdown_completed.connect(self._resume_close)
        else:
            self.media_panel = None

        # ----- Persistent local queue and startup recovery (M6) -----
        if queue is not None:
            self.queue_panel: QueuePanel | None = QueuePanel(queue, parent=self)
        else:
            self.queue_panel = None

        self.home_page = HomePage(self._dispatch_analysis, self)
        self.home_page.analysis_requested.connect(lambda _url, _kind: self.show_page("Resultados"))
        self.video_analysis.analysis_completed.connect(lambda _value: self.show_page("Resultados"))

        self._page_indexes: dict[str, int] = {}
        self._add_page("Início", self.home_page)
        self._add_page(
            "Resultados",
            self._page("Resultados", "Selecione e configure a operação.", self.results_tabs),
        )
        downloads_content: QWidget = self.queue_panel or self._empty(
            "Nenhum download na fila.", "As operações adicionadas aparecerão aqui."
        )
        self._add_page(
            "Downloads",
            self._page("Downloads", "Acompanhe a fila persistente.", downloads_content),
        )
        self.history_page: QWidget = (
            HistoryPageWidget(history, self)
            if history is not None
            else self._empty(
                "Nenhuma operação encontrada.", "As operações realizadas aparecerão nesta área."
            )
        )
        self._add_page(
            "Histórico",
            self._page("Histórico", "Operações realizadas anteriormente.", self.history_page),
        )
        self.settings_page: QWidget = (
            SettingsPage(settings, self)
            if settings is not None
            else self._empty(
                "Configurações indisponíveis", "Não foi possível carregar as preferências."
            )
        )
        self._add_page(
            "Configurações",
            self._page("Configurações", "Preferências do NoxFlow.", self.settings_page),
        )

        self.diagnostics_page = DiagnosticsPage(
            diagnostic_operation,
            cancel_diagnostic,
            prepare=prepare_diagnostic,
            recent_logs=recent_logs,
            open_logs=open_logs,
            parent=self,
        )
        diagnostic_content = QWidget()
        diagnostic_layout = QVBoxLayout(diagnostic_content)
        diagnostic_layout.setContentsMargins(0, 0, 0, 0)
        diagnostic_layout.addWidget(self.diagnostics_page, 1)
        diagnostic_button = QPushButton("Abrir diagnóstico em janela")
        diagnostic_button.setObjectName("openDiagnostic")
        diagnostic_button.clicked.connect(self.open_diagnostic)
        diagnostic_layout.addWidget(diagnostic_button)
        self._add_page(
            "Diagnóstico", self._page("Diagnóstico", "Saúde do ambiente local.", diagnostic_content)
        )

        shell = QWidget()
        shell_layout = QHBoxLayout(shell)
        shell_layout.setContentsMargins(0, 0, 0, 0)
        shell_layout.setSpacing(0)
        sidebar = QFrame()
        sidebar.setObjectName("sideNavigation")
        sidebar.setProperty("role", "card")
        sidebar.setFixedWidth(168)
        sidebar_layout = QVBoxLayout(sidebar)
        sidebar_layout.setContentsMargins(12, 16, 12, 16)
        brand = QLabel("NOX_FLOW")
        brand.setObjectName("applicationTitle")
        version = QLabel(f"Versão {__version__}")
        version.setProperty("role", "muted")
        sidebar_layout.addWidget(brand)
        sidebar_layout.addWidget(version)
        sidebar_layout.addSpacing(16)
        self.navigation = QButtonGroup(self)
        self.navigation.setExclusive(True)
        self.nav_buttons: dict[str, QPushButton] = {}
        for name in ("Início", "Resultados", "Downloads", "Histórico"):
            self._add_nav_button(name, sidebar_layout)
        sidebar_layout.addStretch(1)
        for name in ("Configurações", "Diagnóstico"):
            self._add_nav_button(name, sidebar_layout)
        shell_layout.addWidget(sidebar)
        shell_layout.addWidget(self.pages, 1)
        self.setCentralWidget(shell)
        self.show_page("Início")
        self.home_page.focus_url()

        if isinstance(self.settings_page, SettingsPage):
            self.settings_page.settings_saved.connect(self._apply_product_defaults)
            self._apply_product_defaults(self.settings_page.current_config)

        QShortcut(QKeySequence("Ctrl+L"), self, self._focus_home_url)
        QShortcut(QKeySequence("Ctrl+1"), self, lambda: self.show_page("Início"))
        QShortcut(QKeySequence("Ctrl+2"), self, lambda: self.show_page("Resultados"))
        QShortcut(QKeySequence("Ctrl+3"), self, lambda: self.show_page("Downloads"))

    def _add_page(self, name: str, page: QWidget) -> None:
        self._page_indexes[name] = self.pages.addWidget(page)

    def _add_nav_button(self, name: str, layout: QVBoxLayout) -> None:
        button = QPushButton(name)
        button.setObjectName(f"nav{name.replace('ç', 'c').replace('ó', 'o').replace('í', 'i')}")
        button.setAccessibleName(f"Abrir {name}")
        button.setCheckable(True)
        button.setProperty("nav", True)
        button.clicked.connect(lambda _checked=False, target=name: self.show_page(target))
        self.navigation.addButton(button)
        self.nav_buttons[name] = button
        layout.addWidget(button)

    def show_page(self, name: str) -> None:
        index = self._page_indexes.get(name)
        if index is None:
            return
        self.pages.setCurrentIndex(index)
        button = self.nav_buttons.get(name)
        if button is not None:
            button.setChecked(True)

    def _focus_home_url(self) -> None:
        self.show_page("Início")
        self.home_page.focus_url()

    def _reveal_legacy_panel(self, panel: QWidget, value: str) -> None:
        """Keep direct panel automation/integration compatible with the product shell."""

        if value:
            self.show_page("Resultados")
            self.results_tabs.setCurrentWidget(panel)

    def _dispatch_analysis(self, url: str, kind: SourceKind) -> None:
        if kind is SourceKind.VIDEO:
            self.video_analysis.url_input.setText(url)
            self.results_tabs.setCurrentWidget(self.video_analysis)
            self.video_analysis.start_analysis()
            return
        panel = self.source_analysis
        if panel is None:
            self.home_page.set_busy(False, "Análise de playlist/canal indisponível.")
            return
        panel.url_input.setText(url)
        self.results_tabs.setCurrentWidget(panel)
        panel.start_analysis()

    def _apply_product_defaults(self, value: object) -> None:
        from noxflow.config.models import AppConfig
        from noxflow.domain.media import VideoProfileRequest

        if not isinstance(value, AppConfig):
            return
        media = self.media_panel
        if media is not None and not media._is_running():
            profile = VideoProfileRequest(value.default_video_profile)
            index = media.profile_combo.findData(profile)
            if index >= 0:
                media.profile_combo.setCurrentIndex(index)
            bitrate_index = media.bitrate_combo.findData(value.default_mp3_bitrate)
            if bitrate_index >= 0:
                media.bitrate_combo.setCurrentIndex(bitrate_index)
            media.cover_checkbox.setChecked(value.default_embed_thumbnail)
        transcripts = self.transcript_panel
        if transcripts is not None and not transcripts._is_running():
            format_index = transcripts.format_combo.findData(value.default_transcript_format.value)
            if format_index >= 0:
                transcripts.format_combo.setCurrentIndex(format_index)
            transcripts.batch_language_input.setText(value.default_subtitle_language)
            policy = (
                value.default_subtitle_track_type,
                value.allow_subtitle_type_fallback,
            )
            policy_index = transcripts.batch_track_policy.findData(policy)
            if policy_index >= 0:
                transcripts.batch_track_policy.setCurrentIndex(policy_index)

    @staticmethod
    def _page(title: str, description: str, content: QWidget) -> QWidget:
        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(20, 16, 20, 16)
        heading = QLabel(title)
        heading.setProperty("role", "pageTitle")
        detail = QLabel(description)
        detail.setProperty("role", "muted")
        detail.setWordWrap(True)
        layout.addWidget(heading)
        layout.addWidget(detail)
        layout.addWidget(content, 1)
        page = QScrollArea()
        page.setObjectName(f"page{title}")
        page.setWidgetResizable(True)
        page.setFrameShape(QFrame.Shape.NoFrame)
        page.setWidget(body)
        return page

    @staticmethod
    def _empty(title: str, detail: str) -> QWidget:
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        heading = QLabel(title)
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        description = QLabel(detail)
        description.setAlignment(Qt.AlignmentFlag.AlignCenter)
        description.setWordWrap(True)
        description.setProperty("role", "muted")
        layout.addWidget(heading)
        layout.addWidget(description)
        return widget

    def open_diagnostic(self) -> None:
        if self.diagnostics_page.running:
            self.show_page("Diagnóstico")
            return
        existing = self._dialog
        if existing is not None and existing.isVisible():
            existing.raise_()
            existing.activateWindow()
            return
        dialog = DiagnosticDialog(
            self._diagnostic_operation,
            self._cancel_diagnostic,
            self._prepare_diagnostic,
            self,
        )
        self._dialog = dialog
        self.diagnostics_page.set_external_busy(True)
        dialog.finished.connect(self._clear_dialog)
        dialog.show()

    def _clear_dialog(self) -> None:
        self._dialog = None
        self.diagnostics_page.set_external_busy(False)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self.pages.currentIndex() == self._page_indexes.get("Início"):
            QTimer.singleShot(0, self.home_page.focus_url)

    def closeEvent(self, event: QCloseEvent) -> None:
        if self.queue_panel is not None:
            self.queue_panel.stop_refresh()
        if isinstance(self.settings_page, SettingsPage) and not self.settings_page.shutdown():
            event.ignore()
            return
        if not self.diagnostics_page.shutdown():
            event.ignore()
            return
        if not self.video_analysis.shutdown():
            self._close_after_video = True
            event.ignore()
            return
        if self.source_analysis is not None and not self.source_analysis.shutdown():
            self._close_after_source = True
            event.ignore()
            return
        if self.transcript_panel is not None and not self.transcript_panel.shutdown():
            self._close_after_transcript = True
            event.ignore()
            return
        if self.media_panel is not None and not self.media_panel.shutdown():
            self._close_after_media = True
            event.ignore()
            return
        dialog = self._dialog
        if dialog is not None and dialog.isVisible():
            dialog.close()
            if dialog.isVisible():
                event.ignore()
                return
        event.accept()
        super().closeEvent(event)

    def _resume_close(self) -> None:
        if self._close_after_video:
            self._close_after_video = False
            if self.source_analysis is not None and not self.source_analysis.shutdown():
                self._close_after_source = True
                return
            if self.transcript_panel is not None and not self.transcript_panel.shutdown():
                self._close_after_transcript = True
                return
            if self.media_panel is not None and not self.media_panel.shutdown():
                self._close_after_media = True
                return
            QTimer.singleShot(0, self.close)
            return
        if self._close_after_source:
            self._close_after_source = False
            if self.transcript_panel is not None and not self.transcript_panel.shutdown():
                self._close_after_transcript = True
                return
            if self.media_panel is not None and not self.media_panel.shutdown():
                self._close_after_media = True
                return
            QTimer.singleShot(0, self.close)
            return
        if self._close_after_transcript:
            self._close_after_transcript = False
            if self.media_panel is not None and not self.media_panel.shutdown():
                self._close_after_media = True
                return
            QTimer.singleShot(0, self.close)
            return
        if self._close_after_media:
            self._close_after_media = False
            QTimer.singleShot(0, self.close)

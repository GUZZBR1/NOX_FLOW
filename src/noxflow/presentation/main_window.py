from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QSize, Qt, QTimer, Slot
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
from noxflow.presentation.analysis_flow import AnalysisFlowController
from noxflow.presentation.diagnostic_dialog import DiagnosticDialog
from noxflow.presentation.diagnostics_page import DiagnosticsPage
from noxflow.presentation.floating_panel import FloatingPanel, anchor_top_right
from noxflow.presentation.history_page import HistoryPageWidget
from noxflow.presentation.home_page import HomePage
from noxflow.presentation.media_panel import (
    DiscoverFormatsOperation,
    EnqueueMediaBatchOperation,
    PlanVideoOperation,
)
from noxflow.presentation.output_selector import EnqueueReviewOperation, OutputSelector
from noxflow.presentation.production_page import ProductionPage
from noxflow.presentation.queue_panel import QueuePanel
from noxflow.presentation.recent_downloads import RecentDownloadsSection
from noxflow.presentation.settings_page import SettingsPage
from noxflow.presentation.source_analysis import SourceAnalysisPanel
from noxflow.presentation.theme import icon as themed_icon
from noxflow.presentation.transcript_panel import EnqueueTranscriptBatchOperation
from noxflow.presentation.video_analysis import VideoAnalysisPanel

_NAV_ICONS = {
    "Início": "ri.home-4-line",
    "Produção": "ri.stack-line",
    "Histórico": "ri.history-line",
    "Configurações": "ri.settings-4-line",
}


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
        media_cancel: Callable[[], None] | None = None,
        media_prepare: Callable[[], None] | None = None,
        queue: QueueUiFacade | None = None,
        enqueue_media_batch: EnqueueMediaBatchOperation | None = None,
        enqueue_transcript_batch: EnqueueTranscriptBatchOperation | None = None,
        enqueue_review: EnqueueReviewOperation | None = None,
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
        self._close_pending = False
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
        self._video_tab_index = self.results_tabs.addTab(self.video_analysis, "Vídeo individual")
        self.video_analysis.entry_activated.connect(lambda: self._route_analysis(SourceKind.VIDEO))

        # ----- Source (M3) -----
        if source_analysis is not None and selection_model is not None:
            self.source_analysis: SourceAnalysisPanel | None = SourceAnalysisPanel(
                source_analysis, selection_model, parent=self
            )
            self.source_analysis.setAccessibleName("Itens encontrados")
            self._source_tab_index: int | None = self.results_tabs.addTab(
                self.source_analysis, "Itens encontrados"
            )
            self.source_analysis.entry_activated.connect(
                lambda: self._route_analysis(SourceKind.PLAYLIST)
            )
            # Hidden until a playlist/channel is actually analyzed, so the results
            # page never opens on a tab with nothing relevant to show.
            self.results_tabs.setTabVisible(self._source_tab_index, False)
        else:
            self.source_analysis = None
            self._source_tab_index = None

        # ----- Unified Legenda/Vídeo/Áudio output chooser (M4/M5 merged) -----
        # Replaces the previous, wholly separate "Legendas" and "Vídeo e MP3"
        # tabs: one instance is embedded in the single-video panel, another in
        # the playlist/channel panel, so the same checkbox group and enqueue
        # action apply to both flows without duplicating the underlying
        # transcript/media logic each composes.
        output_available = transcripts is not None or (
            media_discover_formats is not None and media_plan_video is not None
        )
        transcript_discover = (
            (lambda video_id, title: transcripts.discover(video_id, title).tracks)
            if transcripts is not None
            else None
        )
        transcript_cancel = transcripts.cancel if transcripts is not None else None
        transcript_prepare = transcripts.prepare if transcripts is not None else None

        if output_available:
            video_output_selector = OutputSelector(
                transcript_discover=transcript_discover,
                transcript_cancel=transcript_cancel,
                transcript_prepare=transcript_prepare,
                media_discover_formats=media_discover_formats,
                media_plan_video=media_plan_video,
                media_cancel=media_cancel,
                media_prepare=media_prepare,
                enqueue_review=enqueue_review,
                parent=self,
            )
            self.video_analysis.attach_output_selector(video_output_selector)
            video_output_selector.shutdown_completed.connect(self._resume_close)

        if output_available and self.source_analysis is not None:
            source_output_selector = OutputSelector(
                transcript_discover=transcript_discover,
                transcript_cancel=transcript_cancel,
                transcript_prepare=transcript_prepare,
                media_discover_formats=media_discover_formats,
                media_plan_video=media_plan_video,
                media_cancel=media_cancel,
                media_prepare=media_prepare,
                selected_items=self.source_analysis.selected_items,
                enqueue_transcript_batch=enqueue_transcript_batch,
                enqueue_media_batch=enqueue_media_batch,
                parent=self,
            )
            self.source_analysis.attach_output_selector(source_output_selector)
            source_output_selector.shutdown_completed.connect(self._resume_close)

        if selection_model is not None:
            selection_model.add_listener(self._refresh_result_actions)

        self.analysis_flow = AnalysisFlowController(
            self.video_analysis,
            self.source_analysis,
            self,
        )
        self.analysis_flow.route_requested.connect(self._route_analysis)
        self.analysis_flow.shutdown_completed.connect(self._resume_close)
        self.analysis_flow.video_completed.connect(self._on_video_completed)

        # ----- Persistent local queue and startup recovery (M6) -----
        if queue is not None:
            self.queue_panel: QueuePanel | None = QueuePanel(queue, parent=self)
        else:
            self.queue_panel = None

        self.home_page = HomePage(self.analysis_flow.submit_url, self)
        self.analysis_flow.state_changed.connect(self.home_page.set_flow_state)
        self.analysis_flow.status_changed.connect(self.home_page.set_status)

        # Only the primary Início entry gets the recent-downloads strip; the
        # Link copy embedded in Produção stays a bare URL entry point.
        self.recent_downloads: RecentDownloadsSection | None = None
        if history is not None:
            self.recent_downloads = RecentDownloadsSection(history, parent=self)
            self.recent_downloads.item_activated.connect(
                lambda _operation_id: self.show_page("Histórico")
            )
            self.home_page.add_section(self.recent_downloads)

        # Second URL entry point so a new link can be started from inside
        # Produção without leaving the working page; both instances share
        # the same dispatch/flow signals as the primary Início entry.
        self.production_link_page = HomePage(self.analysis_flow.submit_url, self)
        self.production_link_page.setObjectName("productionLinkPage")
        self.production_link_page.url_input.setObjectName("productionLinkUrl")
        self.production_link_page.analyze_button.setObjectName("productionLinkAnalyze")
        self.production_link_page.status_label.setObjectName("productionLinkStatus")
        self.analysis_flow.state_changed.connect(self.production_link_page.set_flow_state)
        self.analysis_flow.status_changed.connect(self.production_link_page.set_status)

        downloads_content: QWidget = self.queue_panel or self._empty(
            "Nenhum download na fila.", "As operações adicionadas aparecerão aqui."
        )
        self.production_page = ProductionPage(
            self.production_link_page,
            self.results_tabs,
            downloads_content,
            parent=self,
        )

        self._page_indexes: dict[str, int] = {}
        self._add_page("Início", self.home_page)

        # The rail sits beside the scroll area, not inside it, so nothing
        # the page scrolls (a long queue, a tall form) can ever carry the
        # rail along with it or land on top of it.
        production_scroll = self._page(
            "Produção",
            "Cole um link, acompanhe o processo e a fila de downloads.",
            self.production_page.stack,
        )
        production_shell = QWidget()
        production_shell.setObjectName("productionShell")
        production_shell_layout = QHBoxLayout(production_shell)
        production_shell_layout.setContentsMargins(0, 0, 0, 0)
        production_shell_layout.setSpacing(0)
        production_shell_layout.addWidget(self.production_page.rail)
        production_shell_layout.addWidget(production_scroll, 1)
        self._add_page("Produção", production_shell)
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

        self.diagnostics_page = DiagnosticsPage(
            diagnostic_operation,
            cancel_diagnostic,
            prepare=prepare_diagnostic,
            recent_logs=recent_logs,
            open_logs=open_logs,
            parent=self,
        )
        self.diagnostics_page.shutdown_completed.connect(self._resume_close)
        self._diagnostic_content = QWidget()
        diagnostic_layout = QVBoxLayout(self._diagnostic_content)
        diagnostic_layout.setContentsMargins(0, 0, 0, 0)
        diagnostic_layout.addWidget(self.diagnostics_page, 1)
        diagnostic_button = QPushButton("Abrir diagnóstico em janela")
        diagnostic_button.setObjectName("openDiagnostic")
        diagnostic_button.setIcon(themed_icon("ri.external-link-line"))
        diagnostic_button.setIconSize(QSize(16, 16))
        diagnostic_button.clicked.connect(self.open_diagnostic)
        diagnostic_layout.addWidget(diagnostic_button)

        self.settings_tabs = QTabWidget()
        self.settings_tabs.setObjectName("settingsTabs")
        self.settings_tabs.addTab(self.settings_page, "Preferências")
        self.settings_tabs.addTab(self._diagnostic_content, "Diagnóstico")
        settings_body = QWidget()
        settings_body_layout = QVBoxLayout(settings_body)
        settings_body_layout.setContentsMargins(0, 0, 0, 0)
        settings_body_layout.addWidget(self.settings_tabs, 1)
        version_label = QLabel(f"Versão {__version__}")
        version_label.setObjectName("settingsVersion")
        version_label.setProperty("role", "muted")
        settings_body_layout.addWidget(version_label)
        self._add_page(
            "Configurações",
            self._page(
                "Configurações",
                "Preferências e diagnóstico do NoxFlow.",
                settings_body,
            ),
        )

        self.setCentralWidget(self.pages)

        # Floats over whichever page is current instead of docking a
        # sidebar column, per the minimalist top-left nav design.
        self.main_nav = FloatingPanel(self.pages, anchor_top_right, margin=14)
        self.main_nav.setObjectName("mainNavRail")
        main_nav_layout = QHBoxLayout(self.main_nav)
        main_nav_layout.setContentsMargins(6, 6, 6, 6)
        main_nav_layout.setSpacing(4)
        self.navigation = QButtonGroup(self)
        self.navigation.setExclusive(True)
        self.nav_buttons: dict[str, QPushButton] = {}
        for name in ("Início", "Produção", "Histórico", "Configurações"):
            self._add_nav_button(name, main_nav_layout)

        self.show_page("Início")
        self.home_page.focus_url()

        if isinstance(self.settings_page, SettingsPage):
            self.settings_page.settings_saved.connect(self._apply_product_defaults)
            self.settings_page.shutdown_completed.connect(self._resume_close)
            self._apply_product_defaults(self.settings_page.current_config)

        QShortcut(QKeySequence("Ctrl+L"), self, self._focus_home_url)
        QShortcut(QKeySequence("Ctrl+1"), self, lambda: self.show_page("Início"))
        QShortcut(QKeySequence("Ctrl+2"), self, self._show_processo)
        QShortcut(QKeySequence("Ctrl+3"), self, self._show_download)

    def _add_page(self, name: str, page: QWidget) -> None:
        self._page_indexes[name] = self.pages.addWidget(page)

    def _add_nav_button(self, name: str, layout: QHBoxLayout) -> None:
        button = QPushButton()
        button.setObjectName(f"nav{name.replace('ç', 'c').replace('ó', 'o').replace('í', 'i')}")
        button.setAccessibleName(f"Abrir {name}")
        button.setToolTip(name)
        button.setCheckable(True)
        button.setProperty("railButton", True)
        icon_name = _NAV_ICONS.get(name)
        if icon_name is not None:
            inactive_icon = themed_icon(icon_name)
            active_icon = themed_icon(icon_name, color="#ffffff")
            button.setIcon(inactive_icon)
            button.setIconSize(QSize(18, 18))
            button.toggled.connect(
                lambda checked, b=button, on=active_icon, off=inactive_icon: b.setIcon(
                    on if checked else off
                )
            )
        button.setFixedSize(36, 36)
        button.clicked.connect(lambda _checked=False, target=name: self.show_page(target))
        self.navigation.addButton(button)
        self.nav_buttons[name] = button
        layout.addWidget(button)

    def show_page(self, name: str) -> None:
        index = self._page_indexes.get(name)
        if index is None:
            return
        was_current = self.pages.currentIndex() == index
        self.pages.setCurrentIndex(index)
        self.main_nav.raise_()
        button = self.nav_buttons.get(name)
        if button is not None:
            button.setChecked(True)
        if (
            name == "Histórico"
            and not was_current
            and isinstance(self.history_page, HistoryPageWidget)
        ):
            self.history_page.refresh()
        if name == "Início" and not was_current and self.recent_downloads is not None:
            self.recent_downloads.refresh()

    def _focus_home_url(self) -> None:
        self.show_page("Início")
        self.home_page.focus_url()

    def _show_processo(self) -> None:
        self.show_page("Produção")
        self.production_page.show_section("processo")

    def _show_download(self) -> None:
        self.show_page("Produção")
        self.production_page.show_section("download")

    def _route_analysis(self, kind: object) -> None:
        if kind is SourceKind.VIDEO:
            self.results_tabs.setTabVisible(self._video_tab_index, True)
            if self._source_tab_index is not None:
                self.results_tabs.setTabVisible(self._source_tab_index, False)
            self.results_tabs.setCurrentWidget(self.video_analysis)
        elif self.source_analysis is not None:
            self.results_tabs.setTabVisible(self._video_tab_index, False)
            assert self._source_tab_index is not None
            self.results_tabs.setTabVisible(self._source_tab_index, True)
            self.results_tabs.setCurrentWidget(self.source_analysis)
        self._show_processo()

    @Slot(object)
    def _on_video_completed(self, value: object) -> None:
        if self.video_analysis.output_selector is not None:
            self.video_analysis.output_selector.set_video(value)
        self._show_processo()

    def _apply_product_defaults(self, value: object) -> None:
        from noxflow.config.models import AppConfig

        if not isinstance(value, AppConfig):
            return
        if self.video_analysis.output_selector is not None:
            self.video_analysis.output_selector.apply_defaults(value)
        if self.source_analysis is not None and self.source_analysis.output_selector is not None:
            self.source_analysis.output_selector.apply_defaults(value)

    def _refresh_result_actions(self) -> None:
        if self.source_analysis is not None and self.source_analysis.output_selector is not None:
            self.source_analysis.output_selector.refresh_actions()

    @staticmethod
    def _page(title: str, description: str, content: QWidget) -> QWidget:
        body = QWidget()
        layout = QVBoxLayout(body)
        # Extra top clearance keeps the heading out from under the floating
        # top-right nav pill, which overlaps content instead of reserving
        # its own layout space. Now that the pill is opaque rather than
        # glass, any residual overlap would visibly clip text, so this
        # keeps a few extra pixels of breathing room below it.
        layout.setContentsMargins(20, 72, 20, 16)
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
            self.show_page("Configurações")
            self.settings_tabs.setCurrentWidget(self._diagnostic_content)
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
        self._resume_close()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        if self.pages.currentIndex() == self._page_indexes.get("Início"):
            QTimer.singleShot(0, self.home_page.focus_url)

    def closeEvent(self, event: QCloseEvent) -> None:
        complete = True
        if isinstance(self.settings_page, SettingsPage):
            complete = self.settings_page.shutdown() and complete
        complete = self.diagnostics_page.shutdown() and complete
        complete = self.analysis_flow.shutdown() and complete
        if self.video_analysis.output_selector is not None:
            complete = self.video_analysis.output_selector.shutdown() and complete
        if self.source_analysis is not None and self.source_analysis.output_selector is not None:
            complete = self.source_analysis.output_selector.shutdown() and complete
        dialog = self._dialog
        if dialog is not None and dialog.isVisible():
            dialog.close()
            if dialog.isVisible():
                complete = False
        if not complete:
            self._close_pending = True
            event.ignore()
            return
        if self.queue_panel is not None:
            self.queue_panel.stop_refresh()
        event.accept()
        super().closeEvent(event)

    def _resume_close(self) -> None:
        if self._close_pending:
            self._close_pending = False
            QTimer.singleShot(0, self.close)

"""Deterministic M7.1 GUI probe for scaled Linux and Windows smoke runs."""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import tempfile
from pathlib import Path
from typing import Any

from noxflow.application.queue_view import (
    ActionCompleted,
    OperationFailed,
    PageCompleted,
    QueueCountersSnapshot,
    QueuePageSnapshot,
    QueueRowSnapshot,
    RecoveryCompleted,
    RecoverySnapshot,
)
from noxflow.domain.queue import ArtifactKind, ArtifactTaskState, RecoveryAction


class _QueueProbeFacade:
    def __init__(self) -> None:
        self.rows: tuple[QueueRowSnapshot, ...] = ()

    def request_page(
        self,
        *,
        offset: int,
        limit: int,
        generation: int,
        completed: PageCompleted,
        failed: OperationFailed,
    ) -> None:
        del failed, limit
        rows = self.rows if offset == 0 else ()
        completed(
            QueuePageSnapshot(
                generation,
                offset,
                len(self.rows),
                rows,
                QueueCountersSnapshot(running=len(rows)),
                paused=False,
            )
        )

    def request_recovery(
        self,
        *,
        generation: int,
        completed: RecoveryCompleted,
        failed: OperationFailed,
    ) -> None:
        del failed
        completed(RecoverySnapshot(generation, ()))

    @staticmethod
    def _complete(generation: int, completed: ActionCompleted) -> None:
        completed(generation, "Ação de probe concluída.")

    def pause_queue(
        self, *, generation: int, completed: ActionCompleted, failed: OperationFailed
    ) -> None:
        del failed
        self._complete(generation, completed)

    def resume_queue(
        self, *, generation: int, completed: ActionCompleted, failed: OperationFailed
    ) -> None:
        del failed
        self._complete(generation, completed)

    def cancel_job(
        self,
        job_id: str,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None:
        del failed, job_id
        self._complete(generation, completed)

    def cancel_task(
        self,
        task_id: str,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None:
        del failed, task_id
        self._complete(generation, completed)

    def cancel_all(
        self, *, generation: int, completed: ActionCompleted, failed: OperationFailed
    ) -> None:
        del failed
        self._complete(generation, completed)

    def manual_retry(
        self,
        task_id: str,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None:
        del failed, task_id
        self._complete(generation, completed)

    def resolve_recovery(
        self,
        task_id: str,
        action: RecoveryAction,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None:
        del action, failed, task_id
        self._complete(generation, completed)


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--scale", type=float, required=True)
    parser.add_argument("--physical-width", type=int, default=1024)
    parser.add_argument("--physical-height", type=int, default=640)
    return parser.parse_args()


def main() -> int:
    arguments = _arguments()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ["QT_SCALE_FACTOR"] = str(arguments.scale)

    from PySide6.QtCore import QSize
    from PySide6.QtWidgets import QApplication, QScrollArea, QWidget

    from noxflow.adapters.filesystem.paths import FixedPathProvider
    from noxflow.application.diagnostics import recent_log_summary
    from noxflow.bootstrap.container import build_foundation
    from noxflow.presentation.main_window import MainWindow
    from noxflow.presentation.theme import apply_product_theme

    app = QApplication.instance() or QApplication(sys.argv)
    if not isinstance(app, QApplication):
        raise RuntimeError("QApplication indisponível")
    apply_product_theme(app)

    with tempfile.TemporaryDirectory(prefix="noxflow-m71-gui-") as directory:
        foundation = build_foundation(FixedPathProvider(Path(directory)))
        queue_probe = _QueueProbeFacade()
        window = MainWindow(
            foundation.diagnostics.execute,
            foundation.diagnostics.cancel,
            foundation.diagnostics.prepare,
            foundation.video_analysis.analyze,
            foundation.video_analysis.cancel,
            foundation.video_analysis.prepare,
            foundation.source_analysis,
            foundation.selection,
            foundation.transcripts,
            media_discover_formats=foundation.media.discover_formats,
            media_plan_video=foundation.media.plan_video,
            media_cancel=foundation.media.cancel,
            media_prepare=foundation.media.prepare,
            queue=queue_probe,
            enqueue_review=foundation.queue.enqueue_review,
            enqueue_media_batch=lambda items, request, mp3, confirmed: (
                foundation.queue.submit_media_batch(
                    items,
                    video_request=request,
                    mp3_profile=mp3,
                    transcode_confirmed=confirmed,
                )
            ),
            enqueue_transcript_batch=foundation.queue.submit_transcript_batch,
            history=foundation.history,
            settings=foundation.settings,
            recent_logs=lambda: recent_log_summary(foundation.paths.logs),
        )
        logical = QSize(
            round(arguments.physical_width / arguments.scale),
            round(arguments.physical_height / arguments.scale),
        )
        window.resize(logical)
        window.show()
        app.processEvents()

        checks: dict[str, bool] = {}
        details: dict[str, Any] = {}
        checks["window_within_target"] = (
            window.width() <= logical.width() and window.height() <= logical.height()
        )
        details["requested_logical_size"] = [logical.width(), logical.height()]
        details["actual_window_size"] = [window.width(), window.height()]
        details["platform_name"] = app.platformName()
        screen = app.primaryScreen()
        details["device_pixel_ratio"] = screen.devicePixelRatio() if screen is not None else None
        details["screen_name"] = screen.name() if screen is not None else None

        window.show_page("Produção")
        window.production_page.show_section("download")
        app.processEvents()
        empty_state = window.findChild(QWidget, "downloadsEmptyState")
        checks["downloads_empty_state_visible"] = bool(
            empty_state is not None and empty_state.isVisibleTo(window)
        )
        queue_probe.rows = (
            QueueRowSnapshot(
                "probe-job",
                "probe-task",
                "Operação de escala",
                ArtifactKind.VIDEO,
                ArtifactTaskState.RUNNING,
                attempt=1,
            ),
        )
        assert window.queue_panel is not None
        window.queue_panel.refresh()
        app.processEvents()

        # The unified output chooser (Legenda/Vídeo/Áudio) reveals its
        # transcript/media config only once the matching checkbox is
        # checked; check "Tudo" on both the single-video and the
        # playlist/channel instance so every essential control below is
        # actually visible for this reachability sweep, matching what a
        # user who wants every output would see.
        selectors = [window.video_analysis.output_selector]
        if window.source_analysis is not None:
            selectors.append(window.source_analysis.output_selector)
        for selector in selectors:
            if selector is not None:
                selector.all_checkbox.setChecked(True)
        app.processEvents()

        page_widgets = {
            "Início": ("homeUrl", "homeAnalyze", "recentDownloadsHeading"),
            "Produção": (
                "productionLinkUrl",
                "productionLinkAnalyze",
                # Both the video-mode and the playlist/channel-mode output
                # selector reuse the same child object names, so
                # ``findChild`` below resolves to whichever comes first in
                # the tree (the video tab's instance); these entries are
                # listed before the source-tab switch further down so the
                # "Vídeo individual" tab is still current when they resolve.
                "videoUrl",
                "analyzeVideo",
                "discoverTranscripts",
                "transcriptTrack",
                "transcriptFormat",
                "discoverMediaFormats",
                "mediaVideoProfile",
                "enqueueOutputs",
                "sourceUrl",
                "analyzeSource",
                "sourceTable",
                "selectAllVisible",
                "queueList",
            ),
            "Histórico": (
                "historySearch",
                "historyTypeFilter",
                "historyStateFilter",
                "historyTable",
                "historyOpenFile",
                "historyOpenFolder",
            ),
            "Configurações": (
                "settingsDestination",
                "chooseSettingsDestination",
                "settingsConcurrency",
                "settingsVideoProfile",
                "settingsAudioBitrate",
                "settingsTranscriptFormat",
                "settingsSubtitleLanguage",
                "settingsSubtitleTrackType",
                "settingsLogLevel",
                "saveSettings",
                "diagnosticsSummary",
                "diagnosticsRecentLogs",
                "runDiagnosticsPage",
                "copyDiagnosticsPage",
                "recentDiagnosticsLogs",
                "openDiagnostic",
            ),
        }
        for page_name, object_names in page_widgets.items():
            window.show_page(page_name)
            app.processEvents()
            page = window.pages.currentWidget()
            if isinstance(page, QScrollArea):
                scroll: QScrollArea | None = page
            elif page_name == "Produção":
                # The rail sits outside the scroll area (see main_window.py),
                # so the page itself is a plain shell wrapping both; find the
                # nested scroll area to keep checking reachability through it
                # exactly as for every other page.
                scroll = page.findChild(QScrollArea)
            else:
                # Início has no page-level scroll area at all; a page-scoped
                # search here would find the recent-downloads strip's own
                # small horizontal scroll area instead, which is unrelated.
                scroll = None
            missing: list[str] = []
            hidden_by_state: list[str] = []
            unreachable: list[str] = []
            for object_name in object_names:
                widget = window.findChild(QWidget, object_name)
                if widget is None:
                    missing.append(object_name)
                    continue
                if page_name == "Produção":
                    assert window.queue_panel is not None
                    for section, container in (
                        ("link", window.production_link_page),
                        ("processo", window.results_tabs),
                        ("download", window.queue_panel),
                    ):
                        if container is widget or container.isAncestorOf(widget):
                            window.production_page.show_section(section)
                            app.processEvents()
                            break
                    for tab_index in range(window.results_tabs.count()):
                        tab = window.results_tabs.widget(tab_index)
                        if tab is not None and (tab is widget or tab.isAncestorOf(widget)):
                            window.results_tabs.setCurrentIndex(tab_index)
                            app.processEvents()
                            break
                if page_name == "Configurações":
                    for tab_index in range(window.settings_tabs.count()):
                        tab = window.settings_tabs.widget(tab_index)
                        if tab is not None and (tab is widget or tab.isAncestorOf(widget)):
                            window.settings_tabs.setCurrentIndex(tab_index)
                            app.processEvents()
                            break
                if not widget.isVisibleTo(window):
                    hidden_by_state.append(object_name)
                    continue
                if scroll is not None:
                    scroll.ensureWidgetVisible(widget, 4, 4)
                    app.processEvents()
                    viewport_rect = scroll.viewport().rect()
                    widget_rect = widget.rect()
                    widget_rect.moveTopLeft(widget.mapTo(scroll.viewport(), widget_rect.topLeft()))
                    if not viewport_rect.intersects(widget_rect):
                        unreachable.append(object_name)
            checks[f"page_{page_name}_essentials_reachable"] = (
                not missing and not hidden_by_state and not unreachable
            )
            horizontal_scroll = bool(
                scroll is not None and scroll.horizontalScrollBar().maximum() > 0
            )
            details[f"page_{page_name}"] = {
                "missing": missing,
                "hidden_by_state": hidden_by_state,
                "unreachable": unreachable,
                "horizontal_scroll": horizontal_scroll,
                "vertical_scroll": bool(
                    scroll is not None and scroll.verticalScrollBar().maximum() > 0
                ),
            }
            if app.platformName() != "offscreen" and logical.width() >= 800:
                checks[f"page_{page_name}_no_horizontal_scroll"] = not horizontal_scroll

        window.open_diagnostic()
        app.processEvents()
        dialog = window._dialog
        checks["diagnostic_dialog_opened"] = dialog is not None and dialog.isVisible()
        if dialog is not None:
            details["diagnostic_dialog_size"] = [dialog.width(), dialog.height()]
            checks["diagnostic_dialog_within_target"] = (
                dialog.width() <= logical.width() and dialog.height() <= logical.height()
            )
            dialog.close()
            app.processEvents()

        window.close()
        foundation.close()
        app.processEvents()
        logging.shutdown()

    failures = sorted(name for name, passed in checks.items() if not passed)
    print(
        json.dumps(
            {
                "scale": arguments.scale,
                "physical_target": [arguments.physical_width, arguments.physical_height],
                "checks": checks,
                "details": details,
                "failures": failures,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())

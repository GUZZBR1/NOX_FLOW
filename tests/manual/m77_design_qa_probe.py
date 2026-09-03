"""Capture the deterministic M7.7 Design QA state matrix."""

from __future__ import annotations

import argparse
import logging
import os
import sys
import tempfile
from datetime import UTC, date, datetime
from pathlib import Path

from m71_gui_probe import _QueueProbeFacade

from noxflow.application.queue_view import (
    OperationFailed as QueueOperationFailed,
)
from noxflow.application.queue_view import (
    PageCompleted as QueuePageCompleted,
)
from noxflow.application.queue_view import (
    QueueCountersSnapshot,
    QueuePageSnapshot,
    QueueRowSnapshot,
    RecoveryCompleted,
    RecoveryRowSnapshot,
    RecoverySnapshot,
)
from noxflow.domain.queue import ArtifactKind, ArtifactTaskState, TaskProgress
from noxflow.ports.history import (
    ActionCompleted as HistoryActionCompleted,
)
from noxflow.ports.history import (
    HistoryFilter,
    HistoryPageSnapshot,
    HistoryRowSnapshot,
)
from noxflow.ports.history import (
    OperationFailed as HistoryOperationFailed,
)
from noxflow.ports.history import (
    PageCompleted as HistoryPageCompleted,
)

_MIB = 1024 * 1024


class _QueueQaFacade(_QueueProbeFacade):
    def __init__(self) -> None:
        super().__init__()
        self.recovery_rows: tuple[RecoveryRowSnapshot, ...] = ()

    def request_page(
        self,
        *,
        offset: int,
        limit: int,
        generation: int,
        completed: QueuePageCompleted,
        failed: QueueOperationFailed,
    ) -> None:
        del failed, limit
        rows = self.rows if offset == 0 else ()
        states = tuple(row.state for row in self.rows)
        pending_states = {
            ArtifactTaskState.PENDING,
            ArtifactTaskState.READY,
            ArtifactTaskState.RETRY_WAIT,
            ArtifactTaskState.PAUSED,
            ArtifactTaskState.INTERRUPTED,
        }
        completed_states = {
            ArtifactTaskState.COMPLETED,
            ArtifactTaskState.SKIPPED_DUPLICATE,
        }
        counters = QueueCountersSnapshot(
            pending=sum(state in pending_states for state in states),
            running=states.count(ArtifactTaskState.RUNNING),
            completed=sum(state in completed_states for state in states),
            failed=states.count(ArtifactTaskState.FAILED),
            cancelled=states.count(ArtifactTaskState.CANCELLED),
        )
        completed(QueuePageSnapshot(generation, offset, len(self.rows), rows, counters, False))

    def request_recovery(
        self,
        *,
        generation: int,
        completed: RecoveryCompleted,
        failed: QueueOperationFailed,
    ) -> None:
        del failed
        completed(RecoverySnapshot(generation, self.recovery_rows))


class _HistoryQaFacade:
    def __init__(self, rows: tuple[HistoryRowSnapshot, ...]) -> None:
        self.rows = rows

    def request_page(
        self,
        filters: HistoryFilter,
        *,
        offset: int,
        limit: int,
        generation: int,
        completed: HistoryPageCompleted,
        failed: HistoryOperationFailed,
    ) -> None:
        del filters, failed
        page = self.rows[offset : offset + limit]
        completed(HistoryPageSnapshot(generation, offset, len(self.rows), page))

    def open_file(
        self,
        operation_id: str,
        *,
        generation: int,
        completed: HistoryActionCompleted,
        failed: HistoryOperationFailed,
    ) -> None:
        del operation_id, failed
        completed(generation, "Arquivo de evidência aberto.")

    def open_folder(
        self,
        operation_id: str,
        *,
        generation: int,
        completed: HistoryActionCompleted,
        failed: HistoryOperationFailed,
    ) -> None:
        del operation_id, failed
        completed(generation, "Pasta de evidência aberta.")


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scale", type=float, required=True)
    parser.add_argument("--physical-width", type=int, default=1024)
    parser.add_argument("--physical-height", type=int, default=640)
    return parser.parse_args()


def _queue_row(
    suffix: str,
    state: ArtifactTaskState,
    artifact: ArtifactKind = ArtifactKind.VIDEO,
) -> QueueRowSnapshot:
    progress = None
    attempt = 0
    short_error = None
    completed_artifacts = 0
    total_artifacts = 0
    if state is ArtifactTaskState.RUNNING:
        attempt = 1
        progress = TaskProgress(1, 64 * _MIB, 100 * _MIB, 2 * _MIB, 18)
    elif state is ArtifactTaskState.COMPLETED:
        attempt = 1
        progress = TaskProgress(1, 100 * _MIB, 100 * _MIB, None, 0)
        completed_artifacts = total_artifacts = 1
    elif state is ArtifactTaskState.FAILED:
        attempt = 3
        short_error = "Não foi possível processar o áudio."
    elif state is ArtifactTaskState.CANCELLED:
        attempt = 1
        short_error = "Cancelado pelo usuário."
    elif state is ArtifactTaskState.INTERRUPTED:
        attempt = 1
        short_error = "Execução interrompida; escolha como recuperar."
    return QueueRowSnapshot(
        f"job-{suffix}",
        f"task-{suffix}",
        f"Operação {suffix.upper()} — vídeo de demonstração com título longo",
        artifact,
        state,
        attempt=attempt,
        progress=progress,
        short_error=short_error,
        completed_artifacts=completed_artifacts,
        total_artifacts=total_artifacts,
    )


def _history_rows() -> tuple[HistoryRowSnapshot, ...]:
    timestamp = datetime(2026, 8, 25, 14, 30, tzinfo=UTC)
    return (
        HistoryRowSnapshot(
            "history-video",
            "Guia completo — São Paulo, 東京 e edição final",
            "Canal Ação & Música",
            "video",
            "Arquivo MP4 concluído.",
            timestamp,
            "Vídeos/guia-completo.mp4",
            "completed",
            True,
        ),
        HistoryRowSnapshot(
            "history-audio",
            "Entrevista longa para teste de truncamento",
            "Canal de entrevistas",
            "audio",
            "Falha ao converter o áudio.",
            timestamp,
            "",
            "failed",
            False,
        ),
        HistoryRowSnapshot(
            "history-caption",
            "Legendas em Português (Brasil)",
            "Canal acessível",
            "transcript",
            "Cancelado pelo usuário.",
            timestamp,
            "",
            "cancelled",
            False,
        ),
    )


def main() -> int:
    arguments = _arguments()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ["QT_SCALE_FACTOR"] = str(arguments.scale)

    from PySide6.QtCore import QSize
    from PySide6.QtWidgets import QApplication

    from noxflow.adapters.filesystem.paths import FixedPathProvider
    from noxflow.application.diagnostics import recent_log_summary
    from noxflow.bootstrap.container import build_foundation
    from noxflow.domain.diagnostics import (
        DatabaseDiagnostic,
        DiagnosticReport,
        PathDiagnostic,
        ToolDiagnostic,
    )
    from noxflow.domain.enums import DiagnosticStatus
    from noxflow.domain.source import SourceAnalysisState, SourceItem
    from noxflow.domain.transcript import SubtitleTrack, TrackType
    from noxflow.domain.video import Availability, VideoMetadata
    from noxflow.presentation.history_page import HistoryPageWidget
    from noxflow.presentation.main_window import MainWindow
    from noxflow.presentation.theme import apply_product_theme

    app = QApplication.instance() or QApplication(sys.argv)
    if not isinstance(app, QApplication):
        raise RuntimeError("QApplication indisponível")
    apply_product_theme(app)
    arguments.output.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="noxflow-m77-design-qa-") as directory:
        foundation = build_foundation(FixedPathProvider(Path(directory)))
        queue = _QueueQaFacade()
        history = _HistoryQaFacade(_history_rows())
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
            queue=queue,
            enqueue_exact_media=lambda metadata, plan, mp3, confirmed, formats: (
                foundation.queue.enqueue_media(
                    metadata,
                    video_plan=plan,
                    mp3_profile=mp3,
                    transcode_confirmed=confirmed,
                    formats=formats,
                )
            ),
            enqueue_media_batch=lambda items, request, mp3, confirmed: (
                foundation.queue.submit_media_batch(
                    items,
                    video_request=request,
                    mp3_profile=mp3,
                    transcode_confirmed=confirmed,
                )
            ),
            enqueue_transcript=foundation.queue.enqueue_transcript,
            enqueue_transcript_batch=foundation.queue.submit_transcript_batch,
            history=history,
            settings=foundation.settings,
            recent_logs=lambda: recent_log_summary(foundation.paths.logs),
        )
        logical_width = round(arguments.physical_width / arguments.scale)
        logical_height = round(arguments.physical_height / arguments.scale)
        window.resize(QSize(logical_width, logical_height))
        window.show()
        app.processEvents()
        source_panel = window.source_analysis
        media_panel = window.media_panel
        transcript_panel = window.transcript_panel
        history_page = window.history_page
        assert source_panel is not None
        assert media_panel is not None
        assert transcript_panel is not None
        assert isinstance(history_page, HistoryPageWidget)
        captured: list[Path] = []

        def capture(name: str) -> None:
            app.processEvents()
            target = arguments.output / f"{name}.png"
            if not window.grab().save(str(target), "PNG") or target.stat().st_size == 0:
                raise OSError(f"Não foi possível salvar {target}.")
            captured.append(target)

        # Home: empty, supported loading state and a real validation error.
        window.show_page("Início")
        capture("01-inicio-vazio")
        window.home_page.url_input.setText("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
        window.home_page.set_busy(True, "Analisando URL…")
        assert not window.home_page.analyze_button.isEnabled()
        capture("02-inicio-analisando")
        window.home_page.set_busy(False)
        window.home_page.url_input.setText("https://example.invalid/video")
        window.home_page.start_analysis()
        assert "reconhecida" in window.home_page.status_label.text()
        capture("03-inicio-erro-url")

        metadata = VideoMetadata(
            "dQw4w9WgXcQ",
            "Guia completo — São Paulo, 東京 e edição final 🎬",
            channel="Canal Ação & Música",
            duration_seconds=754.0,
            upload_date=date(2026, 8, 25),
            description=(
                "Descrição suficientemente longa para validar hierarquia e quebra de linha."
            ),
            view_count=1_234_567,
            availability=Availability.PUBLIC,
            webpage_url="https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        )
        window.video_analysis._complete(metadata, window.video_analysis._generation)
        window._on_video_completed(metadata)
        window.show_page("Resultados")
        window.results_tabs.setCurrentWidget(window.video_analysis)
        assert "Guia completo" in window.video_analysis.result.toPlainText()
        capture("04-resultados-video-preenchido")

        items = tuple(
            SourceItem(
                f"video{i:06d}",
                f"Episódio {i} — conteúdo de demonstração com título longo",
                position=i,
                upload_date=date(2026, 8, 20 + i),
                duration_seconds=120.0 + i * 61,
                availability=Availability.PUBLIC,
                url=f"https://www.youtube.com/watch?v=video{i:06d}",
            )
            for i in range(1, 6)
        )
        source_panel._table_model.append_items(items)
        for item in items[:2]:
            foundation.selection.set_selected(item.video_id, True)
        source_panel.status_label.setText("5 itens analisados; 2 selecionados.")
        source_panel._apply_state(SourceAnalysisState.COMPLETED)
        source_panel._refresh_counts()
        window.results_tabs.setCurrentWidget(source_panel)
        assert source_panel._table_model.rowCount() == 5
        capture("05-resultados-lista-preenchida")

        window.results_tabs.setCurrentWidget(media_panel)
        media_panel.video_checkbox.setChecked(True)
        media_panel.mp3_checkbox.setChecked(False)
        assert media_panel.profile_combo.isEnabled()
        assert not media_panel.bitrate_combo.isEnabled()
        capture("06-midia-somente-video")
        media_panel.video_checkbox.setChecked(False)
        media_panel.mp3_checkbox.setChecked(True)
        assert not media_panel.profile_combo.isEnabled()
        assert media_panel.bitrate_combo.isEnabled()
        capture("07-midia-somente-mp3")
        media_panel.video_checkbox.setChecked(True)
        assert media_panel.profile_combo.isEnabled()
        assert media_panel.bitrate_combo.isEnabled()
        capture("08-midia-video-mp3")

        tracks = (
            SubtitleTrack(
                metadata.video_id,
                "pt-BR",
                "Português (Brasil)",
                TrackType.MANUAL,
                "vtt",
                "https://example.invalid/subtitles/pt-BR.vtt",
            ),
            SubtitleTrack(
                metadata.video_id,
                "en",
                "English",
                TrackType.AUTOMATIC,
                "vtt",
                "https://example.invalid/subtitles/en.vtt",
            ),
        )
        transcript_panel._complete(tracks, transcript_panel._generation, "discover")
        window.results_tabs.setCurrentWidget(transcript_panel)
        assert transcript_panel.track_combo.isEnabled()
        capture("09-legendas-habilitadas")

        assert window.queue_panel is not None
        window.show_page("Downloads")
        queue.rows = ()
        queue.recovery_rows = ()
        window.queue_panel.refresh()
        assert window.queue_panel.model.rowCount() == 0
        capture("10-fila-vazia")
        interrupted = _queue_row("interrompida", ArtifactTaskState.INTERRUPTED)
        queue.rows = (
            _queue_row("pronta", ArtifactTaskState.READY),
            _queue_row("executando", ArtifactTaskState.RUNNING),
            _queue_row("pausada", ArtifactTaskState.PAUSED),
            interrupted,
        )
        queue.recovery_rows = (
            RecoveryRowSnapshot(
                interrupted.job_id,
                interrupted.task_id,
                interrupted.item,
                interrupted.artifact,
                interrupted.state,
                interrupted.attempt,
                "Arquivo parcial encontrado.",
                True,
            ),
        )
        window.queue_panel.refresh()
        window.queue_panel.table.selectRow(1)
        assert window.queue_panel.model.rowCount() == 4
        capture("11-fila-ativa")
        queue.rows = (_queue_row("concluida", ArtifactTaskState.COMPLETED),)
        queue.recovery_rows = ()
        window.queue_panel.refresh()
        window.queue_panel.table.selectRow(0)
        capture("12-fila-concluida")
        queue.rows = (
            _queue_row("falhou", ArtifactTaskState.FAILED, ArtifactKind.AUDIO),
            _queue_row("cancelada", ArtifactTaskState.CANCELLED, ArtifactKind.TRANSCRIPT),
        )
        window.queue_panel.refresh()
        window.queue_panel.table.selectRow(0)
        assert window.queue_panel.retry_button.isEnabled()
        capture("13-fila-falha-cancelamento")

        window.show_page("Histórico")
        history_page.refresh()
        history_page.table.selectRow(0)
        assert history_page.model.rowCount() == 3
        capture("14-historico-preenchido")

        window.show_page("Configurações")
        capture("15-configuracoes")

        ok_report = DiagnosticReport(
            DiagnosticStatus.APPROVED,
            "0.7.7",
            "3.12.10",
            "64-bit",
            "Windows 11",
            (
                ToolDiagnostic("yt-dlp", True, "2026.08.25", "C:/Tools/yt-dlp.exe"),
                ToolDiagnostic("ffmpeg", True, "8.0", "C:/Tools/ffmpeg.exe"),
                ToolDiagnostic("ffprobe", True, "8.0", "C:/Tools/ffprobe.exe"),
            ),
            DatabaseDiagnostic(True, "m77", 7),
            (PathDiagnostic("Downloads", "C:/NoxFlow/Downloads", 80 * 1024**3),),
        )
        warning_report = DiagnosticReport(
            DiagnosticStatus.WARNING,
            "0.7.7",
            "3.12.10",
            "64-bit",
            "Windows 11",
            (
                ToolDiagnostic("yt-dlp", True, "2026.08.25", "C:/Tools/yt-dlp.exe"),
                ToolDiagnostic("ffmpeg", False, detail="não encontrado no PATH"),
                ToolDiagnostic("ffprobe", False, detail="não encontrado no PATH"),
            ),
            DatabaseDiagnostic(True, "m77", 7),
            (PathDiagnostic("Downloads", "C:/NoxFlow/Downloads", 80 * 1024**3),),
            ("Vídeo e MP3 ficam indisponíveis até instalar o FFmpeg.",),
        )
        window.show_page("Diagnóstico")
        window.diagnostics_page._show_report(ok_report)
        assert window.diagnostics_page.status_label.text() == "Estado geral: Tudo certo"
        capture("16-diagnostico-ok")
        window.diagnostics_page._show_report(warning_report)
        assert "ffmpeg" in window.diagnostics_page.summary.toPlainText()
        capture("17-diagnostico-dependencia-ausente")

        if len(captured) != 17:
            raise RuntimeError(f"Matriz incompleta: {len(captured)} de 17 estados.")
        for empty_name, filled_name in (
            ("01-inicio-vazio.png", "02-inicio-analisando.png"),
            ("10-fila-vazia.png", "11-fila-ativa.png"),
            ("16-diagnostico-ok.png", "17-diagnostico-dependencia-ausente.png"),
        ):
            if (arguments.output / empty_name).read_bytes() == (
                arguments.output / filled_name
            ).read_bytes():
                raise RuntimeError(f"Estados visualmente idênticos: {empty_name} e {filled_name}.")

        window.close()
        foundation.close()
        app.processEvents()
        logging.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

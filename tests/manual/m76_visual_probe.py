"""Capture deterministic M7.6 page screenshots for visual review."""

from __future__ import annotations

import argparse
import logging
import os
import sys
import tempfile
from pathlib import Path

from m71_gui_probe import _QueueProbeFacade

from noxflow.application.queue_view import QueueRowSnapshot
from noxflow.domain.queue import ArtifactKind, ArtifactTaskState, TaskProgress


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--scale", type=float, default=1.0)
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=800)
    return parser.parse_args()


def main() -> int:
    arguments = _arguments()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ["QT_SCALE_FACTOR"] = str(arguments.scale)

    from PySide6.QtCore import QSize
    from PySide6.QtWidgets import QApplication

    from noxflow.adapters.filesystem.paths import FixedPathProvider
    from noxflow.application.diagnostics import recent_log_summary
    from noxflow.bootstrap.container import build_foundation
    from noxflow.presentation.main_window import MainWindow
    from noxflow.presentation.theme import apply_product_theme

    app = QApplication.instance() or QApplication(sys.argv)
    if not isinstance(app, QApplication):
        raise RuntimeError("QApplication indisponível")
    apply_product_theme(app)
    arguments.output.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="noxflow-m76-visual-") as directory:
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
            history=foundation.history,
            settings=foundation.settings,
            recent_logs=lambda: recent_log_summary(foundation.paths.logs),
        )
        window.resize(QSize(arguments.width, arguments.height))
        window.show()
        app.processEvents()

        def capture(name: str) -> None:
            app.processEvents()
            target = arguments.output / f"{name}.png"
            if not window.grab().save(str(target), "PNG"):
                raise OSError(f"Não foi possível salvar {target}.")

        window.show_page("Início")
        capture("01-inicio")
        window.show_page("Resultados")
        result_pages = (
            (window.video_analysis, "video"),
            (window.source_analysis, "lista"),
            (window.transcript_panel, "legendas"),
            (window.media_panel, "video-mp3"),
        )
        for widget, name in result_pages:
            if widget is None:
                raise RuntimeError(f"Painel de resultados indisponivel: {name}")
            window.results_tabs.setCurrentWidget(widget)
            capture(f"02-resultados-{name}")
        window.show_page("Downloads")
        capture("03-fila-vazia")
        queue_probe.rows = (
            QueueRowSnapshot(
                "probe-job",
                "probe-task",
                "Video de demonstracao",
                ArtifactKind.VIDEO,
                ArtifactTaskState.RUNNING,
                attempt=1,
                progress=TaskProgress(
                    attempt=1,
                    completed_bytes=32 * 1024 * 1024,
                    total_bytes=100 * 1024 * 1024,
                    speed_bytes_per_second=2 * 1024 * 1024,
                    eta_seconds=34,
                ),
            ),
        )
        assert window.queue_panel is not None
        window.queue_panel.refresh()
        app.processEvents()
        if window.queue_panel.model.rowCount() != 1:
            raise RuntimeError("O estado de fila ativa nao foi aplicado.")
        capture("03-fila-operacao")
        if (arguments.output / "03-fila-vazia.png").read_bytes() == (
            arguments.output / "03-fila-operacao.png"
        ).read_bytes():
            raise RuntimeError("Os estados vazio e ativo da fila sao identicos.")
        for page, name in (
            ("Histórico", "04-historico"),
            ("Configurações", "05-configuracoes"),
            ("Diagnóstico", "06-diagnostico"),
        ):
            window.show_page(page)
            capture(name)

        window.close()
        foundation.close()
        app.processEvents()
        logging.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

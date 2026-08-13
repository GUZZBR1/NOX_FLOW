from __future__ import annotations

import sys

from PySide6.QtCore import QCoreApplication, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QMessageBox

from noxflow import __version__
from noxflow.application.diagnostics import recent_log_summary
from noxflow.bootstrap.container import Foundation, build_foundation
from noxflow.bootstrap.error_reporting import log_exception_if_configured
from noxflow.presentation.errors import install_exception_handler
from noxflow.presentation.main_window import MainWindow
from noxflow.presentation.theme import apply_product_theme


def main() -> int:
    QCoreApplication.setOrganizationName("NoxFlow")
    QCoreApplication.setApplicationName("NoxFlow")
    QCoreApplication.setApplicationVersion(__version__)
    app = QApplication.instance() or QApplication(sys.argv)
    if not isinstance(app, QApplication):
        raise RuntimeError("NoxFlow requer QApplication")
    apply_product_theme(app)
    foundation: Foundation | None = None
    try:
        foundation = build_foundation()
        install_exception_handler()

        def open_logs() -> None:
            if not QDesktopServices.openUrl(QUrl.fromLocalFile(str(foundation.paths.logs))):
                raise OSError("O sistema não conseguiu abrir a pasta de logs.")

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
            media_generate_video=lambda metadata, plan, confirmed: foundation.media.generate_video(
                metadata, plan, transcode_confirmed=confirmed
            ),
            media_generate_mp3=foundation.media.generate_mp3,
            media_cancel=foundation.media.cancel,
            media_prepare=foundation.media.prepare,
            queue=foundation.queue,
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
            open_logs=open_logs,
        )
        app.aboutToQuit.connect(foundation.close)
        window.show()
        return app.exec()
    except Exception:
        log_exception_if_configured("Falha durante a inicialização do NoxFlow")
        QMessageBox.critical(
            None,
            "Falha ao iniciar",
            "O NoxFlow não pôde ser iniciado. Os dados existentes foram preservados.",
        )
        if foundation is not None:
            foundation.close()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

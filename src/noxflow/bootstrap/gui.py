from __future__ import annotations

import os
import sys
from pathlib import Path

from PySide6.QtCore import QCoreApplication, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QApplication, QMessageBox

from noxflow import __version__
from noxflow.adapters.filesystem.instance_lock import InstanceAlreadyRunningError
from noxflow.adapters.filesystem.paths import FixedPathProvider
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
        foundation = build_foundation(_rc_smoke_path_provider())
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
            media_cancel=foundation.media.cancel,
            media_prepare=foundation.media.prepare,
            queue=foundation.queue,
            enqueue_review=foundation.queue.enqueue_review,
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
    except InstanceAlreadyRunningError:
        QMessageBox.warning(
            None,
            "NoxFlow já está aberto",
            "Outra instância do NoxFlow já está usando estes dados.",
        )
        return 1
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


def _rc_smoke_path_provider() -> FixedPathProvider | None:
    """Isolate writable state for an auditable installed-executable smoke.

    Source runs ignore this boundary. Frozen runs require an explicit absolute
    path outside the installed program directory, so normal users retain the
    standard Windows locations and the release audit cannot write into {app}.
    """
    if not getattr(sys, "frozen", False):
        return None
    raw_root = os.environ.get("NOXFLOW_RC_SMOKE_ROOT", "").strip()
    if not raw_root:
        return None
    candidate = Path(raw_root)
    if not candidate.is_absolute():
        raise RuntimeError("NOXFLOW_RC_SMOKE_ROOT must be an absolute path")
    root = candidate.resolve()
    program_directory = Path(sys.executable).resolve().parent
    if root == program_directory or program_directory in root.parents:
        raise RuntimeError("NOXFLOW_RC_SMOKE_ROOT must be outside the program directory")
    return FixedPathProvider(root)


if __name__ == "__main__":
    raise SystemExit(main())

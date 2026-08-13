from __future__ import annotations

from PySide6.QtCore import QCoreApplication

from noxflow import __version__
from noxflow.bootstrap.console import print_json
from noxflow.bootstrap.container import Foundation, build_foundation
from noxflow.bootstrap.error_reporting import log_exception_if_configured


def main() -> int:
    QCoreApplication.setOrganizationName("NoxFlow")
    QCoreApplication.setApplicationName("NoxFlow")
    QCoreApplication.setApplicationVersion(__version__)
    foundation: Foundation | None = None
    try:
        foundation = build_foundation()
        print_json({"status": "ok", "revision": foundation.database.current_revision()})
        return 0
    except Exception:
        log_exception_if_configured("Falha durante a migração explícita")
        print_json(
            {
                "status": "error",
                "message": "Não foi possível atualizar o banco. Os dados foram preservados.",
            }
        )
        return 2
    finally:
        if foundation is not None:
            foundation.close()


if __name__ == "__main__":
    raise SystemExit(main())

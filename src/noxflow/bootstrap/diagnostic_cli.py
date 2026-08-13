from __future__ import annotations

from dataclasses import asdict

from PySide6.QtCore import QCoreApplication

from noxflow import __version__
from noxflow.bootstrap.console import print_json
from noxflow.bootstrap.container import build_foundation
from noxflow.bootstrap.error_reporting import log_exception_if_configured


def main() -> int:
    QCoreApplication.setOrganizationName("NoxFlow")
    QCoreApplication.setApplicationName("NoxFlow")
    QCoreApplication.setApplicationVersion(__version__)
    try:
        foundation = build_foundation()
    except Exception:
        log_exception_if_configured("Falha durante a inicialização do diagnóstico não visual")
        print_json(
            {
                "status": "error",
                "message": (
                    "Não foi possível inicializar o diagnóstico. Verifique os diretórios e "
                    "consulte os logs quando disponíveis."
                ),
            }
        )
        return 2
    try:
        foundation.diagnostics.prepare()
        report = foundation.diagnostics.execute()
        print_json(asdict(report))
        return 0 if report.database.available else 2
    except Exception:
        log_exception_if_configured("Falha durante a execução do diagnóstico não visual")
        print_json(
            {
                "status": "error",
                "message": "Não foi possível concluir o diagnóstico. Consulte os logs.",
            }
        )
        return 2
    finally:
        foundation.close()


if __name__ == "__main__":
    raise SystemExit(main())

from __future__ import annotations

import logging
import sys
from types import TracebackType

from PySide6.QtWidgets import QMessageBox

_LOGGER = logging.getLogger(__name__)


def install_exception_handler() -> None:
    def handle(
        error_type: type[BaseException],
        error: BaseException,
        traceback: TracebackType | None,
    ) -> None:
        _LOGGER.error("Exceção não tratada", exc_info=(error_type, error, traceback))
        QMessageBox.critical(
            None,
            "Erro inesperado",
            "O NoxFlow encontrou um erro inesperado. Consulte o arquivo de log para detalhes.",
        )

    sys.excepthook = handle

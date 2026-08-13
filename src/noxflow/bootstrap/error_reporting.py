from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler


def log_exception_if_configured(message: str) -> None:
    root = logging.getLogger()
    if any(isinstance(handler, RotatingFileHandler) for handler in root.handlers):
        logging.getLogger("noxflow.bootstrap").exception(message)

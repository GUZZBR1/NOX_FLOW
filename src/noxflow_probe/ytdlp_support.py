from __future__ import annotations


class QuietYtdlpLogger:
    """Impede que o yt-dlp exponha mensagens técnicas antes do mapeamento da CLI."""

    def debug(self, message: str) -> None:
        del message

    def info(self, message: str) -> None:
        del message

    def warning(self, message: str) -> None:
        del message

    def error(self, message: str) -> None:
        del message

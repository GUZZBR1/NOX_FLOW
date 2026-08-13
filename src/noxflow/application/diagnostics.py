from dataclasses import dataclass
from pathlib import Path

from noxflow.config.models import AppPaths
from noxflow.domain.diagnostics import DiagnosticReport
from noxflow.domain.sanitization import sanitize_technical_text
from noxflow.ports.foundation import DatabaseGateway, DiagnosticPort


@dataclass(slots=True)
class RunDiagnostics:
    collector: DiagnosticPort
    database: DatabaseGateway
    paths: AppPaths

    def prepare(self) -> None:
        self.collector.prepare()

    def execute(self) -> DiagnosticReport:
        return self.collector.collect(self.paths, self.database.diagnose())

    def cancel(self) -> None:
        self.collector.cancel()


def recent_log_summary(
    logs_directory: Path,
    *,
    max_bytes: int = 64 * 1024,
    max_lines: int = 200,
) -> str:
    """Read only a bounded tail of the current log and sanitize it for display."""

    if max_bytes < 1 or max_lines < 1:
        raise ValueError("limites de log devem ser positivos")
    path = logs_directory / "noxflow.log"
    try:
        with path.open("rb") as stream:
            stream.seek(0, 2)
            size = stream.tell()
            stream.seek(max(0, size - max_bytes))
            content = stream.read(max_bytes)
    except OSError:
        return "Nenhum log recente disponível."
    text = content.decode("utf-8", errors="replace")
    if size > max_bytes:
        _, separator, text = text.partition("\n")
        if not separator:
            text = ""
    lines = text.splitlines()[-max_lines:]
    if not lines:
        return "Nenhum log recente disponível."
    return sanitize_technical_text("\n".join(lines))

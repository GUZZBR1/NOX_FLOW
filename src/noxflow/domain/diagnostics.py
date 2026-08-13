from __future__ import annotations

from dataclasses import dataclass

from noxflow.domain.enums import DiagnosticStatus
from noxflow.domain.sanitization import sanitize_technical_text


@dataclass(frozen=True, slots=True)
class ToolDiagnostic:
    name: str
    available: bool
    version: str | None = None
    location: str | None = None
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class DatabaseDiagnostic:
    available: bool
    revision: str | None
    schema_version: int | None
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class PathDiagnostic:
    name: str
    display_value: str
    free_bytes: int | None = None
    available: bool = True
    writable: bool = True
    detail: str | None = None


@dataclass(frozen=True, slots=True)
class DiagnosticReport:
    status: DiagnosticStatus
    app_version: str
    python_version: str
    python_architecture: str
    operating_system: str
    tools: tuple[ToolDiagnostic, ...]
    database: DatabaseDiagnostic
    paths: tuple[PathDiagnostic, ...]
    messages: tuple[str, ...] = ()

    def sanitized_summary(self) -> str:
        schema_version = (
            str(self.database.schema_version) if self.database.schema_version is not None else "n/d"
        )
        lines = [
            f"NoxFlow {self.app_version}",
            f"Estado: {self.status.value}",
            f"Python: {self.python_version} ({self.python_architecture})",
            f"Sistema: {self.operating_system}",
        ]
        lines.extend(
            f"{tool.name}: {tool.version or 'indisponível'}"
            + (f"; local={tool.location}" if tool.location else "")
            + (f" ({tool.detail})" if tool.detail else "")
            for tool in self.tools
        )
        lines.append(
            f"Banco: {'disponível' if self.database.available else 'indisponível'}; "
            f"revisão={self.database.revision or 'n/d'}; "
            f"schema={schema_version}"
            + (f" ({self.database.detail})" if self.database.detail else "")
        )
        lines.extend(
            f"{path.name}: {path.display_value}; "
            f"{'gravável' if path.writable else 'sem escrita'}"
            + (f"; livre={_format_bytes(path.free_bytes)}" if path.free_bytes is not None else "")
            + (f" ({path.detail})" if path.detail else "")
            for path in self.paths
        )
        lines.extend(self.messages)
        return sanitize_technical_text("\n".join(lines))


def _format_bytes(value: int) -> str:
    gibibytes = value / (1024**3)
    return f"{gibibytes:.1f} GiB"

from __future__ import annotations

from pathlib import Path
from typing import Protocol

from noxflow.config.models import AppConfig, AppPaths
from noxflow.domain.diagnostics import DatabaseDiagnostic, DiagnosticReport, ToolDiagnostic


class PathProvider(Protocol):
    def resolve(self) -> AppPaths: ...


class ConfigurationStore(Protocol):
    def load(self, path: Path) -> AppConfig: ...

    def save(self, path: Path, config: AppConfig) -> None: ...


class DatabaseGateway(Protocol):
    def migrate(self) -> str: ...

    def diagnose(self) -> DatabaseDiagnostic: ...

    def close(self) -> None: ...


class ToolInspector(Protocol):
    def inspect(self, name: str) -> ToolDiagnostic: ...

    def cancel(self) -> None: ...

    def reset(self) -> None: ...


class DiagnosticPort(Protocol):
    def prepare(self) -> None: ...

    def collect(self, paths: AppPaths, database: DatabaseDiagnostic) -> DiagnosticReport: ...

    def cancel(self) -> None: ...

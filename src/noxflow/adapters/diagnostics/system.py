from __future__ import annotations

import importlib
import os
import platform
import shutil
import subprocess
from pathlib import Path

from noxflow import __version__
from noxflow.adapters.media.ytdlp_command import ytdlp_helper_path
from noxflow.config.models import AppPaths
from noxflow.domain.diagnostics import (
    DatabaseDiagnostic,
    DiagnosticReport,
    PathDiagnostic,
    ToolDiagnostic,
)
from noxflow.domain.enums import DiagnosticStatus
from noxflow.ports.foundation import ToolInspector


class SystemDiagnosticCollector:
    def __init__(self, tool_inspector: ToolInspector) -> None:
        self._tools = tool_inspector

    def prepare(self) -> None:
        self._tools.reset()

    def collect(self, paths: AppPaths, database: DatabaseDiagnostic) -> DiagnosticReport:
        tools = (
            self._inspect_ytdlp(),
            self._tools.inspect("ffmpeg"),
            self._tools.inspect("ffprobe"),
        )
        path_reports = tuple(
            _inspect_path(name, path)
            for name, path in (
                ("Dados", paths.data),
                ("Configuração", paths.config),
                ("Logs", paths.logs),
                ("Cache", paths.cache),
                ("Temporários", paths.temporary),
                ("Resultados", paths.results),
            )
        )
        path_problem = any(not path.available or not path.writable for path in path_reports)
        low_space = any(
            path.free_bytes is not None and path.free_bytes < 1024**3 for path in path_reports
        )
        if not database.available:
            status = DiagnosticStatus.ERROR
        elif all(tool.available for tool in tools) and not path_problem and not low_space:
            status = DiagnosticStatus.APPROVED
        else:
            status = DiagnosticStatus.WARNING
        messages = tuple(
            [
                _tool_message(tool)
                for tool in tools
                if not tool.available and tool.detail != "diagnóstico cancelado"
            ]
            + [f"{path.name}: {path.detail}" for path in path_reports if path.detail is not None]
            + (
                ["Banco de dados indisponível; histórico e fila persistente não funcionarão."]
                if not database.available
                else []
            )
        )
        return DiagnosticReport(
            status=status,
            app_version=__version__,
            python_version=platform.python_version(),
            python_architecture=platform.architecture()[0],
            operating_system=platform.platform(),
            tools=tools,
            database=database,
            paths=path_reports,
            messages=messages,
        )

    def cancel(self) -> None:
        self._tools.cancel()

    @staticmethod
    def _inspect_ytdlp() -> ToolDiagnostic:
        helper = ytdlp_helper_path()
        if helper is not None:
            if not helper.is_file():
                return ToolDiagnostic("yt-dlp", False, detail="helper não encontrado na instalação")
            try:
                completed = subprocess.run(
                    [str(helper), "--version"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=5.0,
                    check=False,
                    creationflags=0x08000000 if os.name == "nt" else 0,
                )
            except subprocess.TimeoutExpired:
                return ToolDiagnostic("yt-dlp", False, detail="tempo limite excedido")
            except OSError as error:
                return ToolDiagnostic("yt-dlp", False, detail=type(error).__name__)
            version_lines = completed.stdout.strip().splitlines()
            if completed.returncode == 0 and version_lines:
                return ToolDiagnostic(
                    "yt-dlp", True, version=version_lines[0], location=_safe_path(helper)
                )
            return ToolDiagnostic("yt-dlp", False, detail="o helper retornou erro")
        try:
            module = importlib.import_module("yt_dlp.version")
            version = str(getattr(module, "__version__", "desconhecida"))
            return ToolDiagnostic("yt-dlp", True, version=version)
        except ImportError:
            return ToolDiagnostic("yt-dlp", False, detail="pacote Python não encontrado")


def _safe_path(path: Path) -> str:
    try:
        return str(Path("~") / path.resolve().relative_to(Path.home().resolve()))
    except (OSError, ValueError):
        return str(path)


def _free_bytes(path: Path) -> int | None:
    try:
        return shutil.disk_usage(path).free
    except OSError:
        return None


def _inspect_path(name: str, path: Path) -> PathDiagnostic:
    try:
        available = path.is_dir()
        writable = available and os.access(path, os.W_OK)
    except OSError:
        available = False
        writable = False
    free_bytes = _free_bytes(path) if available else None
    detail: str | None = None
    if not available:
        detail = "diretório indisponível"
    elif not writable:
        detail = "diretório sem permissão de escrita"
    elif free_bytes is not None and free_bytes < 1024**3:
        detail = "menos de 1 GiB livre; downloads podem falhar"
    return PathDiagnostic(
        name=name,
        display_value=_safe_path(path),
        free_bytes=free_bytes,
        available=available,
        writable=writable,
        detail=detail,
    )


def _tool_message(tool: ToolDiagnostic) -> str:
    impact = {
        "yt-dlp": "análise e downloads ficam indisponíveis",
        "ffmpeg": "merge, remux e conversão de áudio/vídeo ficam indisponíveis",
        "ffprobe": "a validação final de mídia fica indisponível",
    }.get(tool.name, "recurso dependente fica indisponível")
    return f"{tool.name}: {tool.detail or 'indisponível'}; {impact}."

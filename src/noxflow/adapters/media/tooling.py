from __future__ import annotations

import os
import shutil
import subprocess
import threading
from contextlib import suppress
from pathlib import Path

from noxflow.domain.diagnostics import ToolDiagnostic
from noxflow.domain.sanitization import sanitize_technical_text


class CancellableToolInspector:
    def __init__(self, timeout_seconds: float = 5.0) -> None:
        self._timeout = timeout_seconds
        self._lock = threading.Lock()
        self._process: subprocess.Popen[str] | None = None
        self._cancelled = threading.Event()

    def inspect(self, name: str) -> ToolDiagnostic:
        if self._cancelled.is_set():
            return ToolDiagnostic(name, False, detail="diagnóstico cancelado")
        location = shutil.which(name)
        if location is None:
            return ToolDiagnostic(name, False, detail="não encontrado no PATH")
        creation_flags = 0x08000000 if os.name == "nt" else 0
        process: subprocess.Popen[str] | None = None
        try:
            process = subprocess.Popen(
                [location, "-version"],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=creation_flags,
                shell=False,
            )
            with self._lock:
                self._process = process
            stdout, stderr = process.communicate(timeout=self._timeout)
            output = stdout or stderr
            version = sanitize_technical_text(output.splitlines()[0].strip()) if output else None
            expected_prefix = f"{name.lower()} version "
            available = (
                process.returncode == 0
                and bool(version)
                and version is not None
                and version.lower().startswith(expected_prefix)
            )
            return ToolDiagnostic(
                name,
                available,
                version=version,
                location=_safe_location(Path(location)),
                detail=(
                    None
                    if available
                    else (
                        "saída de versão não reconhecida"
                        if process.returncode == 0
                        else "a ferramenta retornou erro"
                    )
                ),
            )
        except subprocess.TimeoutExpired:
            if process is not None:
                process.kill()
                process.communicate()
            return ToolDiagnostic(name, False, detail="tempo limite excedido")
        except OSError as error:
            return ToolDiagnostic(name, False, detail=type(error).__name__)
        finally:
            with self._lock:
                self._process = None

    def cancel(self) -> None:
        self._cancelled.set()
        with self._lock:
            process = self._process
        if process is not None and process.poll() is None:
            with suppress(OSError):
                process.kill()

    def reset(self) -> None:
        self._cancelled.clear()


def _safe_location(path: Path) -> str:
    home = Path.home()
    try:
        return str(Path("~") / path.relative_to(home))
    except ValueError:
        return str(path)

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from noxflow.adapters.diagnostics.system import SystemDiagnosticCollector
from noxflow.adapters.filesystem.paths import FixedPathProvider
from noxflow.adapters.media.tooling import CancellableToolInspector
from noxflow.domain.diagnostics import DatabaseDiagnostic
from noxflow.domain.enums import DiagnosticStatus


class FakeProcess:
    def __init__(
        self,
        args: list[str],
        *,
        output: str = "ffmpeg version 9.0\n",
        returncode: int = 0,
        timeout: bool = False,
        **kwargs: Any,
    ) -> None:
        del args, kwargs
        self.returncode = returncode
        self.output = output
        self.timeout = timeout
        self.killed = False

    def communicate(self, timeout: float | None = None) -> tuple[str, str]:
        if self.timeout and not self.killed:
            raise subprocess.TimeoutExpired("ffmpeg", timeout or 0.0)
        return self.output, ""

    def kill(self) -> None:
        self.killed = True
        self.returncode = -9

    def poll(self) -> int | None:
        return None if not self.killed else self.returncode


def test_tool_available_and_version_is_parsed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda name: f"/tools com espaço/{name}")

    def create_process(args: list[str], **kwargs: Any) -> FakeProcess:
        assert args == ["/tools com espaço/ffmpeg", "-version"]
        assert kwargs["shell"] is False
        return FakeProcess(args, **kwargs)

    monkeypatch.setattr(subprocess, "Popen", create_process)
    result = CancellableToolInspector().inspect("ffmpeg")
    assert result.available
    assert result.version == "ffmpeg version 9.0"


def test_unexpected_or_sensitive_version_output_is_safe(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("shutil.which", lambda name: f"/tools/{name}")
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: FakeProcess([], output=""))
    empty = CancellableToolInspector().inspect("ffmpeg")
    assert not empty.available
    assert empty.detail == "saída de versão não reconhecida"

    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda *args, **kwargs: FakeProcess(
            [], output="ffmpeg version 9.0 password=secret /home/alice/private\n"
        ),
    )
    safe = CancellableToolInspector().inspect("ffmpeg")
    assert safe.available
    assert safe.version is not None
    assert "secret" not in safe.version
    assert "alice" not in safe.version

    monkeypatch.setattr(
        subprocess,
        "Popen",
        lambda *args, **kwargs: FakeProcess([], output="not actually a version\n"),
    )
    unexpected = CancellableToolInspector().inspect("ffmpeg")
    assert not unexpected.available
    assert unexpected.detail == "saída de versão não reconhecida"


def test_tool_missing_timeout_and_execution_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("shutil.which", lambda name: None)
    assert not CancellableToolInspector().inspect("ffprobe").available

    monkeypatch.setattr("shutil.which", lambda name: f"/tools/{name}")
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs: FakeProcess([], timeout=True))
    assert CancellableToolInspector(timeout_seconds=0.01).inspect("ffmpeg").detail == (
        "tempo limite excedido"
    )

    def fail(*args: object, **kwargs: object) -> FakeProcess:
        raise OSError("secret")

    monkeypatch.setattr(subprocess, "Popen", fail)
    assert CancellableToolInspector().inspect("ffmpeg").detail == "OSError"


def test_aggregate_status_warns_for_missing_tools(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("shutil.which", lambda name: None)
    paths = FixedPathProvider(tmp_path).resolve()
    report = SystemDiagnosticCollector(CancellableToolInspector()).collect(
        paths, DatabaseDiagnostic(True, "0001", 1)
    )
    assert report.status is DiagnosticStatus.WARNING
    assert (
        "~" not in report.sanitized_summary() or str(Path.home()) not in report.sanitized_summary()
    )


def test_aggregate_status_errors_for_database_failure(tmp_path: Path) -> None:
    paths = FixedPathProvider(tmp_path).resolve()
    report = SystemDiagnosticCollector(CancellableToolInspector()).collect(
        paths, DatabaseDiagnostic(False, None, None)
    )
    assert report.status is DiagnosticStatus.ERROR


def test_cancel_before_collection_is_not_cleared_by_start(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("shutil.which", lambda name: None)
    collector = SystemDiagnosticCollector(CancellableToolInspector())
    collector.cancel()
    first = collector.collect(
        FixedPathProvider(tmp_path).resolve(), DatabaseDiagnostic(True, "0001", 1)
    )
    assert all(tool.detail == "diagnóstico cancelado" for tool in first.tools[1:])
    collector.prepare()
    second = collector.collect(
        FixedPathProvider(tmp_path).resolve(), DatabaseDiagnostic(True, "0001", 1)
    )
    assert all(tool.detail == "não encontrado no PATH" for tool in second.tools[1:])

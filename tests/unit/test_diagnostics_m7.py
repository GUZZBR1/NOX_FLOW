from __future__ import annotations

from pathlib import Path

import pytest

from noxflow.adapters.diagnostics.system import SystemDiagnosticCollector
from noxflow.adapters.filesystem.paths import FixedPathProvider
from noxflow.application.diagnostics import recent_log_summary
from noxflow.domain.diagnostics import DatabaseDiagnostic, ToolDiagnostic
from noxflow.domain.enums import DiagnosticStatus


class AvailableTools:
    def inspect(self, name: str) -> ToolDiagnostic:
        return ToolDiagnostic(name, True, version=f"{name} version 1")

    def cancel(self) -> None:
        pass

    def reset(self) -> None:
        pass


def test_unwritable_destination_is_actionable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = FixedPathProvider(tmp_path).resolve()
    real_access = __import__("os").access
    monkeypatch.setattr(
        "noxflow.adapters.diagnostics.system.os.access",
        lambda path, mode: False if Path(path) == paths.results else real_access(path, mode),
    )
    report = SystemDiagnosticCollector(AvailableTools()).collect(
        paths, DatabaseDiagnostic(True, "0005_queue_technical_detail", 5)
    )
    destination = next(path for path in report.paths if path.name == "Resultados")
    assert report.status is DiagnosticStatus.WARNING
    assert not destination.writable
    assert "sem permissão de escrita" in report.sanitized_summary()


def test_low_space_is_reported_without_real_disk_dependency(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = FixedPathProvider(tmp_path).resolve()
    monkeypatch.setattr("noxflow.adapters.diagnostics.system._free_bytes", lambda path: 100)
    report = SystemDiagnosticCollector(AvailableTools()).collect(
        paths, DatabaseDiagnostic(True, "0005_queue_technical_detail", 5)
    )
    assert report.status is DiagnosticStatus.WARNING
    assert "menos de 1 GiB" in report.sanitized_summary()


def test_recent_log_summary_is_bounded_and_sanitized(tmp_path: Path) -> None:
    log = tmp_path / "noxflow.log"
    log.write_text(
        "old\n" * 500
        + "token=secret https://example.invalid/private /home/alice/video.mp4\n"
        + "última linha\n",
        encoding="utf-8",
    )
    summary = recent_log_summary(tmp_path, max_bytes=180, max_lines=2)
    assert "old" not in summary
    assert "secret" not in summary
    assert "example.invalid" not in summary
    assert "/home/alice" not in summary
    assert "última linha" in summary


def test_recent_log_summary_handles_missing_file(tmp_path: Path) -> None:
    assert recent_log_summary(tmp_path) == "Nenhum log recente disponível."

"""Escritor de exportação para um destino do Windows (ex.: pendrive), acessado pelo WSL.

O WSL não monta a letra do pendrive. Por isso a cópia roda no PowerShell do Windows, com um
script gerado e um CSV com os caminhos. Cada arquivo só conta como copiado se o tamanho no
destino bater com o da origem; nada é sobrescrito (`Copy-Item` sem `-Force` e checagem prévia).
"""

from __future__ import annotations

import csv
import os
import shutil
import subprocess
import tempfile
from collections.abc import Sequence
from pathlib import Path

from noxflow.application.export import ExportItem

_POWERSHELL = "powershell.exe"
_COPY_TIMEOUT_SECONDS = 4 * 60 * 60
_LIST_TIMEOUT_SECONDS = 300


def _ps_quote(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def windows_unc(linux_path: Path) -> str:
    distro = os.environ.get("WSL_DISTRO_NAME", "Ubuntu")
    return "\\\\wsl.localhost\\" + distro + str(linux_path).replace("/", "\\")


class PowerShellWriter:
    def __init__(self, destination: str, *, work_root: Path | None = None) -> None:
        self._destination = destination
        self._work_root = work_root or Path("/tmp")

    def list_files(self) -> dict[str, int]:
        command = (
            "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
            f"Get-ChildItem -LiteralPath {_ps_quote(self._destination)} -File | "
            "ForEach-Object { $_.Name + '|' + $_.Length }"
        )
        output = self._run(["-NoProfile", "-Command", command], timeout=_LIST_TIMEOUT_SECONDS)
        files: dict[str, int] = {}
        for line in output.splitlines():
            name, sep, size = line.rpartition("|")
            if sep and size.strip().isdigit():
                files[name] = int(size)
        return files

    def copy(self, items: Sequence[ExportItem]) -> dict[str, int]:
        if not items:
            return {}
        work = Path(tempfile.mkdtemp(prefix="noxflow-export-", dir=self._work_root))
        try:
            csv_path = work / "copy.csv"
            with csv_path.open("w", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle)
                writer.writerow(["order", "source", "target"])
                for index, item in enumerate(items, start=1):
                    writer.writerow([index, windows_unc(item.source), item.target_name])
            script_path = work / "copy.ps1"
            script_path.write_text(self._copy_script(windows_unc(csv_path)), encoding="utf-8-sig")
            output = self._run(
                ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File", windows_unc(script_path)],
                timeout=_COPY_TIMEOUT_SECONDS,
            )
        finally:
            shutil.rmtree(work, ignore_errors=True)
        sizes: dict[str, int] = {}
        for line in output.splitlines():
            parts = line.split("|", 2)
            if len(parts) == 3 and parts[0] == "OK" and parts[2].strip().isdigit():
                sizes[parts[1]] = int(parts[2])
        return sizes

    def _copy_script(self, csv_unc: str) -> str:
        return f"""[Console]::OutputEncoding = [Text.Encoding]::UTF8
$dir = {_ps_quote(self._destination)}
$rows = Import-Csv -LiteralPath {_ps_quote(csv_unc)} -Encoding UTF8
foreach ($r in $rows) {{
  $target = Join-Path $dir $r.target
  if (Test-Path -LiteralPath $target) {{ Write-Output ("ERR|" + $r.target + "|exists"); continue }}
  try {{
    Copy-Item -LiteralPath $r.source -Destination $target -ErrorAction Stop
    $len = (Get-Item -LiteralPath $target).Length
    Write-Output ("OK|" + $r.target + "|" + $len)
  }} catch {{
    Write-Output ("ERR|" + $r.target + "|" + $_.Exception.Message)
  }}
}}
"""

    def _run(self, arguments: list[str], *, timeout: int) -> str:
        completed = subprocess.run(
            [_POWERSHELL, *arguments],
            cwd="/mnt/c",
            capture_output=True,
            timeout=timeout,
            check=False,
        )
        return completed.stdout.decode("utf-8", errors="replace")

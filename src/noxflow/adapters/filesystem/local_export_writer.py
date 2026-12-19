"""Escritor de exportação para uma pasta acessível diretamente pelo sistema."""

from __future__ import annotations

import shutil
from collections.abc import Sequence
from pathlib import Path

from noxflow.application.export import ExportItem


class LocalFolderWriter:
    def __init__(self, destination: Path) -> None:
        self._destination = destination

    def list_files(self) -> dict[str, int]:
        if not self._destination.is_dir():
            return {}
        return {
            entry.name: entry.stat().st_size
            for entry in self._destination.iterdir()
            if entry.is_file()
        }

    def copy(self, items: Sequence[ExportItem]) -> dict[str, int]:
        self._destination.mkdir(parents=True, exist_ok=True)
        sizes: dict[str, int] = {}
        for item in items:
            target = self._destination / item.target_name
            # 'xb' refuses to overwrite: an existing file is never replaced.
            with item.source.open("rb") as source, target.open("xb") as handle:
                shutil.copyfileobj(source, handle)
            sizes[item.target_name] = target.stat().st_size
        return sizes

"""Registro, por destino, dos IDs de vídeo já exportados com sucesso."""

from __future__ import annotations

import json
import os
from collections.abc import Iterable
from pathlib import Path
from typing import Any


class ExportManifest:
    """One JSON file: ``{destination: {video_id: {"name": ..., "size": ...}}}``.

    Writes are atomic (temporary file + ``os.replace``), so an interrupted run never leaves a
    truncated manifest behind.
    """

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    def exported_ids(self, destination: str) -> set[str]:
        return set(self._load().get(destination, {}))

    def record(self, destination: str, entries: Iterable[tuple[str, str, int]]) -> None:
        data = self._load()
        bucket = data.setdefault(destination, {})
        for video_id, name, size in entries:
            bucket[video_id] = {"name": name, "size": size}
        self._save(data)

    def _load(self) -> dict[str, dict[str, Any]]:
        if not self._path.exists():
            return {}
        loaded = json.loads(self._path.read_text(encoding="utf-8"))
        if not isinstance(loaded, dict):
            raise ValueError("manifesto de exportação inválido")
        return loaded

    def _save(self, data: dict[str, dict[str, Any]]) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self._path.with_suffix(self._path.suffix + ".tmp")
        temporary.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temporary, self._path)

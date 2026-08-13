"""Recovery inspection boundary kept independent from filesystem adapters."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Protocol, runtime_checkable

from noxflow.domain.queue import ArtifactTask
from noxflow.ports.queue import ArtifactTaskRecord


@dataclass(frozen=True, slots=True)
class RecoveryInspection:
    completed: bool = False
    relative_path: Path | None = None
    resumable: bool = False
    detail: str = ""

    def __post_init__(self) -> None:
        if self.completed != (self.relative_path is not None):
            raise ValueError("completed recovery inspection requires a final path")


class ArtifactRecoveryInspector(Protocol):
    def inspect(self, task: ArtifactTask) -> RecoveryInspection: ...

    def discard_staging(self, task: ArtifactTaskRecord) -> None: ...


@runtime_checkable
class RecoveryPreparation(Protocol):
    def prepare_recovery(self) -> None: ...

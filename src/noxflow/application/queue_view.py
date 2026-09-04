"""Presentation-neutral DTOs and asynchronous facade port for the M6 queue."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from noxflow.domain.queue import ArtifactKind, ArtifactTaskState, RecoveryAction, TaskProgress


@dataclass(frozen=True, slots=True)
class QueueCountersSnapshot:
    pending: int = 0
    running: int = 0
    completed: int = 0
    failed: int = 0
    cancelled: int = 0

    def __post_init__(self) -> None:
        if any(
            isinstance(value, bool) or value < 0
            for value in (
                self.pending,
                self.running,
                self.completed,
                self.failed,
                self.cancelled,
            )
        ):
            raise ValueError("queue counters must be non-negative integers")


@dataclass(frozen=True, slots=True)
class QueueRowSnapshot:
    job_id: str
    task_id: str
    item: str
    artifact: ArtifactKind
    state: ArtifactTaskState
    attempt: int = 0
    max_attempts: int = 3
    progress: TaskProgress | None = None
    short_error: str | None = None
    technical_detail: str | None = None
    completed_artifacts: int = 0
    total_artifacts: int = 0

    def __post_init__(self) -> None:
        if not self.job_id or not self.task_id or not self.item.strip():
            raise ValueError("queue row requires stable ids and an item label")
        if self.attempt < 0 or self.max_attempts < 1 or self.attempt > self.max_attempts:
            raise ValueError("invalid queue attempt counters")
        if not 0 <= self.completed_artifacts <= self.total_artifacts:
            raise ValueError("invalid aggregate artifact counters")


@dataclass(frozen=True, slots=True)
class QueuePageSnapshot:
    generation: int
    offset: int
    total_rows: int
    rows: tuple[QueueRowSnapshot, ...]
    counters: QueueCountersSnapshot
    paused: bool

    def __post_init__(self) -> None:
        if self.generation < 0 or self.offset < 0 or self.total_rows < 0:
            raise ValueError("invalid queue page coordinates")
        if self.offset + len(self.rows) > self.total_rows:
            raise ValueError("queue page exceeds its reported total")


@dataclass(frozen=True, slots=True)
class RecoveryRowSnapshot:
    job_id: str
    task_id: str
    item: str
    artifact: ArtifactKind
    state: ArtifactTaskState
    attempt: int
    detail: str = ""
    resumable: bool = False

    def __post_init__(self) -> None:
        if not self.job_id or not self.task_id or not self.item.strip() or self.attempt < 0:
            raise ValueError("invalid recovery row")


@dataclass(frozen=True, slots=True)
class RecoverySnapshot:
    generation: int
    rows: tuple[RecoveryRowSnapshot, ...]

    def __post_init__(self) -> None:
        if self.generation < 0:
            raise ValueError("invalid recovery generation")


PageCompleted = Callable[[QueuePageSnapshot], None]
RecoveryCompleted = Callable[[RecoverySnapshot], None]
ActionCompleted = Callable[[int, str | None], None]
OperationFailed = Callable[[int, str], None]


class QueueUiFacade(Protocol):
    """Non-blocking application surface consumed by the Qt presentation."""

    def request_page(
        self,
        *,
        offset: int,
        limit: int,
        generation: int,
        completed: PageCompleted,
        failed: OperationFailed,
    ) -> None: ...

    def request_recovery(
        self,
        *,
        generation: int,
        completed: RecoveryCompleted,
        failed: OperationFailed,
    ) -> None: ...

    def pause_queue(
        self, *, generation: int, completed: ActionCompleted, failed: OperationFailed
    ) -> None: ...

    def resume_queue(
        self, *, generation: int, completed: ActionCompleted, failed: OperationFailed
    ) -> None: ...

    def cancel_job(
        self,
        job_id: str,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None: ...

    def cancel_task(
        self,
        task_id: str,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None: ...

    def cancel_all(
        self, *, generation: int, completed: ActionCompleted, failed: OperationFailed
    ) -> None: ...

    def manual_retry(
        self,
        task_id: str,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None: ...

    def resolve_recovery(
        self,
        task_id: str,
        action: RecoveryAction,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None: ...

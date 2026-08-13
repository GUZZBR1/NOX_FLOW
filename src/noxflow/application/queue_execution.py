"""Typed execution boundary between the M6 scheduler and artifact services."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from threading import Lock
from typing import Protocol

from noxflow.domain.queue import ArtifactKind, ArtifactTask, TaskProgress


class ExecutionOutcomeKind(StrEnum):
    """Outcomes understood by the scheduler; artifact details stay behind the executor."""

    COMPLETED = "completed"
    SKIPPED_DUPLICATE = "skipped_duplicate"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


@dataclass(frozen=True, slots=True)
class ExecutionFailure:
    """Sanitized failure persisted with an attempt.

    ``technical_detail`` is deliberately separate from the short user-facing
    message.  Adapters must not put command lines, credentials, or raw payloads
    in either value.
    """

    error_code: str
    message: str
    technical_detail: str | None = None
    external_code: str | None = None

    def __post_init__(self) -> None:
        if not self.error_code.strip():
            raise ValueError("execution failure requires an error code")
        if not self.message.strip():
            raise ValueError("execution failure requires a message")


@dataclass(frozen=True, slots=True)
class TaskExecutionOutcome:
    kind: ExecutionOutcomeKind
    failure: ExecutionFailure | None = None
    relative_path: str | None = None

    def __post_init__(self) -> None:
        failed = self.kind in {
            ExecutionOutcomeKind.FAILED,
            ExecutionOutcomeKind.CANCELLED,
            ExecutionOutcomeKind.INTERRUPTED,
        }
        if failed != (self.failure is not None):
            raise ValueError("execution outcome and failure are inconsistent")
        if failed and self.relative_path is not None:
            raise ValueError("failed execution outcome cannot publish a path")
        if self.relative_path is not None and not self.relative_path.strip():
            raise ValueError("published relative path must not be empty")

    @classmethod
    def completed(cls, relative_path: str | None = None) -> TaskExecutionOutcome:
        return cls(ExecutionOutcomeKind.COMPLETED, relative_path=relative_path)

    @classmethod
    def duplicate(cls, relative_path: str | None = None) -> TaskExecutionOutcome:
        return cls(ExecutionOutcomeKind.SKIPPED_DUPLICATE, relative_path=relative_path)

    @classmethod
    def failed(
        cls,
        error_code: str,
        message: str,
        *,
        technical_detail: str | None = None,
        external_code: str | None = None,
    ) -> TaskExecutionOutcome:
        return cls(
            ExecutionOutcomeKind.FAILED,
            ExecutionFailure(error_code, message, technical_detail, external_code),
        )

    @classmethod
    def cancelled(cls, message: str = "A subtarefa foi cancelada.") -> TaskExecutionOutcome:
        return cls(
            ExecutionOutcomeKind.CANCELLED,
            ExecutionFailure("queue_cancelled", message),
        )

    @classmethod
    def interrupted(cls, message: str = "A subtarefa foi interrompida.") -> TaskExecutionOutcome:
        return cls(
            ExecutionOutcomeKind.INTERRUPTED,
            ExecutionFailure("interrupted", message),
        )


class CancellationSignal:
    """Thread-safe cooperative cancellation with an optional adapter hook."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._cancelled = False
        self._callbacks: list[Callable[[], None]] = []

    def is_cancelled(self) -> bool:
        with self._lock:
            return self._cancelled

    def register(self, callback: Callable[[], None]) -> None:
        """Register process cancellation; invoke immediately after a prior cancel."""
        invoke = False
        with self._lock:
            if self._cancelled:
                invoke = True
            else:
                self._callbacks.append(callback)
        if invoke:
            callback()

    def cancel(self) -> None:
        callbacks: tuple[Callable[[], None], ...]
        with self._lock:
            if self._cancelled:
                return
            self._cancelled = True
            callbacks = tuple(self._callbacks)
            self._callbacks.clear()
        for callback in callbacks:
            try:
                callback()
            except Exception:
                # Cancellation is best-effort at this boundary. The scheduler
                # still converges the persistent state after the worker returns.
                continue


@dataclass(frozen=True, slots=True)
class ExecutionContext:
    """Per-attempt context. The token rejects callbacks from stale attempts."""

    attempt_number: int
    execution_token: str
    cancellation: CancellationSignal
    report_progress: Callable[[TaskProgress], None]

    def __post_init__(self) -> None:
        if self.attempt_number < 1:
            raise ValueError("attempt number must be positive")
        if not self.execution_token:
            raise ValueError("execution token must not be empty")

    def is_cancelled(self) -> bool:
        return self.cancellation.is_cancelled()

    def on_cancel(self, callback: Callable[[], None]) -> None:
        self.cancellation.register(callback)

    def progress(
        self,
        *,
        completed_bytes: int | None = None,
        total_bytes: int | None = None,
        speed_bytes_per_second: float | None = None,
        eta_seconds: float | None = None,
    ) -> None:
        self.report_progress(
            TaskProgress(
                attempt=self.attempt_number,
                completed_bytes=completed_bytes,
                total_bytes=total_bytes,
                speed_bytes_per_second=speed_bytes_per_second,
                eta_seconds=eta_seconds,
            )
        )


class QueueTaskExecutor(Protocol):
    """Artifact execution port implemented by an application-level bridge."""

    def execute(self, task: ArtifactTask, context: ExecutionContext) -> TaskExecutionOutcome: ...


ArtifactHandler = Callable[[ArtifactTask, ExecutionContext], TaskExecutionOutcome]


class DispatchingTaskExecutor:
    """Small bridge that dispatches immutable plan snapshots by artifact kind."""

    def __init__(self, handlers: Mapping[ArtifactKind, ArtifactHandler]) -> None:
        self._handlers = dict(handlers)

    def execute(self, task: ArtifactTask, context: ExecutionContext) -> TaskExecutionOutcome:
        handler = self._handlers.get(task.artifact_kind)
        if handler is None:
            return TaskExecutionOutcome.failed(
                "invalid_configuration",
                "Não há executor configurado para este artefato.",
            )
        if context.is_cancelled():
            return TaskExecutionOutcome.cancelled()
        return handler(task, context)

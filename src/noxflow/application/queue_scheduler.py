"""Bounded, persistence-driven scheduler for the local M6 artifact queue."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from threading import BoundedSemaphore, Condition, Lock, Thread
from typing import Protocol
from uuid import uuid4

from noxflow.application.queue_execution import (
    CancellationSignal,
    ExecutionContext,
    ExecutionFailure,
    ExecutionOutcomeKind,
    QueueTaskExecutor,
    TaskExecutionOutcome,
)
from noxflow.application.queue_policy import ConcurrencyPolicy, RetryPolicy
from noxflow.domain.queue import (
    ArtifactTaskId,
    ArtifactTaskState,
    JobId,
    QueueError,
    QueueErrorCode,
    QueueEvent,
    QueueEventKind,
    ResourceClass,
    TaskProgress,
)
from noxflow.ports.queue import AttemptState, ClaimedTask, QueueRepository


class QueueClock(Protocol):
    """Injectable wall/monotonic clock; tests can advance retry time without sleeping."""

    def now(self) -> datetime: ...


class SystemQueueClock:
    def now(self) -> datetime:
        return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class SchedulerSnapshot:
    running: bool
    paused: bool
    stopping: bool
    recovery_complete: bool
    concurrency: int
    active_workers: int
    active_heavy_ffmpeg: int


@dataclass(slots=True)
class _ActiveExecution:
    claim: ClaimedTask
    cancellation: CancellationSignal
    interrupted: bool = False
    durably_interrupted: bool = False


QueueEventCallback = Callable[[QueueEvent], None]


class QueueScheduler:
    """Run a fixed worker pool over atomic FIFO repository claims.

    Only the configured number of worker threads are initially created (at most
    four). Workers materialize exactly
    one claimed task at a time; the number of persisted queue entries therefore
    has no effect on thread/future/process count. Pausing only closes the dispatch
    gate and deliberately does not suspend an already-running process.
    """

    MAX_WORKERS = 4

    def __init__(
        self,
        repository: QueueRepository,
        executor: QueueTaskExecutor,
        *,
        concurrency: ConcurrencyPolicy | None = None,
        retry_policy: RetryPolicy | None = None,
        clock: QueueClock | None = None,
        poll_interval_seconds: float = 0.1,
        on_event: QueueEventCallback | None = None,
        worker_namespace: str | None = None,
    ) -> None:
        if poll_interval_seconds <= 0 or poll_interval_seconds > 5:
            raise ValueError("scheduler poll interval must be in (0, 5]")
        self._repository = repository
        self._executor = executor
        self._policy = concurrency or ConcurrencyPolicy()
        self._retry_policy = retry_policy or RetryPolicy()
        self._clock = clock or SystemQueueClock()
        self._poll_interval = poll_interval_seconds
        self._on_event = on_event
        self._worker_namespace = worker_namespace or f"local-{uuid4().hex[:12]}"

        self._condition = Condition(Lock())
        self._persistence_lock = Lock()
        self._heavy_slots = BoundedSemaphore(self._policy.heavy_ffmpeg_limit)
        self._threads: list[Thread] = []
        self._active: dict[str, _ActiveExecution] = {}
        self._active_heavy = 0
        self._started = False
        self._paused = False
        self._stopping = False
        self._recovery_complete = False

    def mark_recovery_complete(self) -> None:
        """Open the startup gate only after reconciliation has finished."""
        with self._condition:
            self._recovery_complete = True
            self._condition.notify_all()

    def start(self) -> None:
        with self._condition:
            if self._started:
                return
            if not self._recovery_complete:
                raise QueueError(
                    QueueErrorCode.RECOVERY_FAILED,
                    "A fila não pode iniciar antes da recuperação.",
                )
            self._started = True
            self._stopping = False
            self._threads = [
                Thread(
                    target=self._worker_loop,
                    args=(index,),
                    name=f"noxflow-queue-{index + 1}",
                    daemon=True,
                )
                for index in range(self._policy.limit)
            ]
            threads = tuple(self._threads)
        for thread in threads:
            thread.start()

    def pause(self) -> None:
        """Prevent claims after this call returns; running work remains untouched."""
        with self._condition:
            self._paused = True
            self._condition.notify_all()

    def resume(self) -> None:
        with self._condition:
            if self._stopping:
                raise QueueError(
                    QueueErrorCode.SCHEDULER_STOPPED,
                    "O scheduler já está encerrando.",
                )
            self._paused = False
            self._condition.notify_all()

    def set_concurrency(self, limit: int) -> None:
        """Apply a validated new general limit to the next available claim."""
        new_threads: tuple[Thread, ...] = ()
        with self._condition:
            self._policy = ConcurrencyPolicy(
                limit=limit,
                heavy_ffmpeg_limit=min(self._policy.heavy_ffmpeg_limit, limit),
            )
            if self._started and not self._stopping and len(self._threads) < limit:
                first = len(self._threads)
                created = tuple(
                    Thread(
                        target=self._worker_loop,
                        args=(index,),
                        name=f"noxflow-queue-{index + 1}",
                        daemon=True,
                    )
                    for index in range(first, limit)
                )
                self._threads.extend(created)
                new_threads = created
            self._condition.notify_all()
        for thread in new_threads:
            thread.start()

    def wake(self) -> None:
        """Notify workers after enqueue or after advancing an injected clock."""
        with self._condition:
            self._condition.notify_all()

    def cancel_task(self, task_id: ArtifactTaskId) -> bool:
        now = self._clock.now()
        changed = self._repository.cancel_task(task_id, now=now)
        with self._condition:
            active = self._active.get(task_id.value)
            if active is not None:
                active.cancellation.cancel()
            self._condition.notify_all()
        return changed or active is not None

    def cancel_job(self, job_id: JobId) -> int:
        now = self._clock.now()
        changed = self._repository.cancel_job(job_id, now=now)
        with self._condition:
            for active in self._active.values():
                if active.claim.task.task.job_id == job_id:
                    active.cancellation.cancel()
            self._condition.notify_all()
        return changed

    def cancel_all(self) -> int:
        now = self._clock.now()
        changed = self._repository.cancel_all(now=now)
        with self._condition:
            for active in self._active.values():
                active.cancellation.cancel()
            self._condition.notify_all()
        return changed

    def retry_task(self, task_id: ArtifactTaskId) -> bool:
        """Start a new explicit retry cycle; automatic attempt history is preserved."""
        changed = self._repository.manual_retry(task_id, now=self._clock.now())
        if changed:
            self.wake()
        return changed

    def shutdown(self, *, timeout_seconds: float = 8.0) -> bool:
        """Cooperatively cancel, wait a bound, then persist any abandoned work."""
        if timeout_seconds < 0:
            raise ValueError("shutdown timeout must not be negative")
        deadline = time.monotonic() + timeout_seconds
        with self._condition:
            self._stopping = True
            self._paused = True
            for active in self._active.values():
                active.interrupted = True
            cancellations = tuple(active.cancellation for active in self._active.values())
            threads = tuple(self._threads)
            self._condition.notify_all()

        cancel_threads = tuple(
            Thread(
                target=cancellation.cancel,
                daemon=True,
                name=f"noxflow-queue-cancel-{index + 1}",
            )
            for index, cancellation in enumerate(cancellations)
        )
        for thread in cancel_threads:
            thread.start()
        for thread in cancel_threads:
            thread.join(max(0.0, deadline - time.monotonic()))
        for thread in threads:
            remaining = max(0.0, deadline - time.monotonic())
            thread.join(remaining)
        clean = all(not thread.is_alive() for thread in (*cancel_threads, *threads))
        if not clean:
            # Execution-token CAS makes any callback from a late, uncooperative
            # handler stale after this durable interruption.
            with self._persistence_lock:
                with self._condition:
                    for active in self._active.values():
                        active.durably_interrupted = True
                self._repository.interrupt_abandoned(now=self._clock.now())
        with self._condition:
            if clean:
                self._threads.clear()
                self._started = False
            self._condition.notify_all()
        return clean

    def snapshot(self) -> SchedulerSnapshot:
        with self._condition:
            return SchedulerSnapshot(
                running=self._started and not self._stopping,
                paused=self._paused,
                stopping=self._stopping,
                recovery_complete=self._recovery_complete,
                concurrency=self._policy.limit,
                active_workers=len(self._active),
                active_heavy_ffmpeg=self._active_heavy,
            )

    def _worker_loop(self, worker_index: int) -> None:
        worker_id = f"{self._worker_namespace}:{worker_index + 1}"
        while True:
            try:
                claim = self._next_claim(worker_index, worker_id)
            except Exception:
                with self._condition:
                    if self._stopping:
                        return
                    self._condition.wait(self._poll_interval)
                continue
            if claim is None:
                with self._condition:
                    if self._stopping:
                        return
                continue
            try:
                self._execute_claim(claim)
            except Exception:
                # A repository failure leaves the durable claim recoverable on
                # restart, but must not permanently shrink the bounded pool.
                continue

    def _next_claim(self, worker_index: int, worker_id: str) -> ClaimedTask | None:
        with self._condition:
            while True:
                if self._stopping:
                    return None
                if (
                    self._paused
                    or worker_index >= self._policy.limit
                    or len(self._active) >= self._policy.limit
                ):
                    self._condition.wait(self._poll_interval)
                    continue
                self._repository.release_due_retries(now=self._clock.now())
                allowed = set(ResourceClass)
                if self._active_heavy >= self._policy.heavy_ffmpeg_limit:
                    allowed.remove(ResourceClass.FFMPEG_HEAVY)
                claim = self._repository.claim_next_task(
                    now=self._clock.now(),
                    worker_id=worker_id,
                    allowed_resources=frozenset(allowed),
                )
                if claim is None:
                    self._condition.wait(self._poll_interval)
                    continue
                cancellation = CancellationSignal()
                self._active[claim.task.task.id.value] = _ActiveExecution(claim, cancellation)
                if claim.task.task.resource_class is ResourceClass.FFMPEG_HEAVY:
                    self._heavy_slots.acquire()
                    self._active_heavy += 1
                return claim

    def _execute_claim(self, claim: ClaimedTask) -> None:
        task = claim.task.task
        token = claim.attempt.execution_token
        with self._condition:
            active = self._active[task.id.value]
        context = ExecutionContext(
            # History numbering is global, while task.attempt_count is the
            # current automatic/manual retry-cycle counter.
            attempt_number=task.attempt_count,
            execution_token=token,
            cancellation=active.cancellation,
            report_progress=lambda progress: self._record_progress(claim, progress),
        )
        self._emit(
            QueueEvent(
                QueueEventKind.ATTEMPT_STARTED,
                claim.attempt.started_at,
                task.job_id,
                task.id,
                state_from=None,
                state_to=ArtifactTaskState.RUNNING.value,
                attempt=claim.attempt.attempt_number,
            )
        )
        try:
            if context.is_cancelled():
                outcome = TaskExecutionOutcome.cancelled()
            else:
                outcome = self._executor.execute(task, context)
        except Exception as error:
            outcome = _unexpected_failure(error)
        with self._condition:
            active = self._active[task.id.value]
            if active.interrupted and outcome.kind is ExecutionOutcomeKind.CANCELLED:
                outcome = TaskExecutionOutcome.interrupted()
        try:
            with self._persistence_lock:
                with self._condition:
                    abandoned = self._active[task.id.value].durably_interrupted
                if not abandoned:
                    self._persist_outcome(claim, outcome)
        finally:
            with self._condition:
                self._active.pop(task.id.value, None)
                if task.resource_class is ResourceClass.FFMPEG_HEAVY:
                    self._active_heavy -= 1
                    self._heavy_slots.release()
                self._condition.notify_all()

    def _record_progress(self, claim: ClaimedTask, progress: TaskProgress) -> None:
        task = claim.task.task
        with self._persistence_lock:
            with self._condition:
                active = self._active.get(task.id.value)
                if active is None or active.durably_interrupted:
                    return
            updated = self._repository.update_progress(
                task.id,
                execution_token=claim.attempt.execution_token,
                progress=progress,
                now=self._clock.now(),
            )
        if updated is None:
            return
        self._emit(
            QueueEvent(
                QueueEventKind.PROGRESS_CHANGED,
                self._clock.now(),
                task.job_id,
                task.id,
                attempt=progress.attempt,
            )
        )

    def _persist_outcome(self, claim: ClaimedTask, outcome: TaskExecutionOutcome) -> None:
        task = claim.task.task
        token = claim.attempt.execution_token
        now = self._clock.now()
        target, attempt_state, failure, retry_due = self._resolve_outcome(claim, outcome, now)
        original_failure = outcome.failure
        updated = self._repository.finish_task_attempt(
            task.id,
            execution_token=token,
            target=target,
            attempt_state=attempt_state,
            now=now,
            retry_due_at=retry_due,
            error_code=failure.error_code if failure else None,
            error_message=failure.message if failure else None,
            external_code=failure.external_code if failure else None,
            technical_detail=failure.technical_detail if failure else None,
            attempt_error_code=original_failure.error_code if original_failure else None,
            attempt_error_message=original_failure.message if original_failure else None,
            attempt_external_code=original_failure.external_code if original_failure else None,
            attempt_technical_detail=(
                original_failure.technical_detail if original_failure else None
            ),
            relative_path=outcome.relative_path,
        )
        # A missing result means a concurrent cancellation/recovery already won
        # the token-CAS and closed or interrupted the attempt transactionally.
        current = self._repository.get_task(task.id) if updated is None else updated
        final_state = current.task.state if current is not None else target
        self._emit(
            QueueEvent(
                QueueEventKind.ATTEMPT_FINISHED,
                now,
                task.job_id,
                task.id,
                state_from=ArtifactTaskState.RUNNING.value,
                state_to=final_state.value,
                attempt=claim.attempt.attempt_number,
                error_code=failure.error_code if failure else None,
            )
        )

    def _resolve_outcome(
        self,
        claim: ClaimedTask,
        outcome: TaskExecutionOutcome,
        now: datetime,
    ) -> tuple[ArtifactTaskState, AttemptState, ExecutionFailure | None, datetime | None]:
        if outcome.kind is ExecutionOutcomeKind.COMPLETED:
            return ArtifactTaskState.COMPLETED, AttemptState.SUCCEEDED, None, None
        if outcome.kind is ExecutionOutcomeKind.SKIPPED_DUPLICATE:
            return ArtifactTaskState.SKIPPED_DUPLICATE, AttemptState.SUCCEEDED, None, None
        failure = outcome.failure
        if failure is None:  # guarded by TaskExecutionOutcome, useful for type narrowing
            raise AssertionError("terminal execution outcome without failure")
        if outcome.kind is ExecutionOutcomeKind.CANCELLED:
            return ArtifactTaskState.CANCELLED, AttemptState.CANCELLED, failure, None
        if outcome.kind is ExecutionOutcomeKind.INTERRUPTED:
            return ArtifactTaskState.INTERRUPTED, AttemptState.INTERRUPTED, failure, None
        decision = self._retry_policy.decide(
            attempt_number=claim.task.task.attempt_count,
            error_code=failure.error_code,
            now=now,
        )
        if decision.should_retry and claim.task.task.attempt_count >= claim.task.task.max_attempts:
            failure = ExecutionFailure(
                QueueErrorCode.RETRY_EXHAUSTED.value,
                failure.message,
                failure.technical_detail,
                failure.external_code,
            )
            return ArtifactTaskState.FAILED, AttemptState.FAILED, failure, None
        if decision.should_retry:
            return ArtifactTaskState.RETRY_WAIT, AttemptState.FAILED, failure, decision.due_at
        if decision.terminal_error is QueueErrorCode.RETRY_EXHAUSTED:
            failure = ExecutionFailure(
                QueueErrorCode.RETRY_EXHAUSTED.value,
                failure.message,
                failure.technical_detail,
                failure.external_code,
            )
        return ArtifactTaskState.FAILED, AttemptState.FAILED, failure, None

    def _emit(self, event: QueueEvent) -> None:
        callback = self._on_event
        if callback is None:
            return
        try:
            callback(event)
        except Exception:
            # Observers cannot control scheduler state or worker lifetime.
            return


def _unexpected_failure(error: Exception) -> TaskExecutionOutcome:
    code = getattr(error, "code", "internal_execution_error")
    normalized_code = getattr(code, "value", str(code))
    message = getattr(error, "user_message", "A subtarefa falhou durante a execução.")
    return TaskExecutionOutcome.failed(str(normalized_code), str(message))

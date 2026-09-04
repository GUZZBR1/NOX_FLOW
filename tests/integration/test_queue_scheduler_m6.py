from __future__ import annotations

import time
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Event, Lock

import pytest

from noxflow.adapters.database.gateway import SqliteDatabaseGateway
from noxflow.application.queue_execution import ExecutionContext, TaskExecutionOutcome
from noxflow.application.queue_policy import ConcurrencyPolicy
from noxflow.application.queue_scheduler import QueueScheduler
from noxflow.domain.queue import (
    ArtifactKind,
    ArtifactTask,
    ArtifactTaskId,
    ArtifactTaskState,
    Job,
    JobId,
    PlanSnapshot,
    QueueError,
    QueueErrorCode,
    ResourceClass,
)
from noxflow.ports.queue import AttemptState

NOW = datetime(2026, 8, 12, 12, tzinfo=UTC)


class FakeClock:
    def __init__(self) -> None:
        self._now = NOW
        self._lock = Lock()

    def now(self) -> datetime:
        with self._lock:
            return self._now

    def advance(self, seconds: int) -> None:
        with self._lock:
            self._now += timedelta(seconds=seconds)


def wait_until(predicate: object, *, timeout: float = 4.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():  # type: ignore[operator]
            return
        time.sleep(0.005)
    raise AssertionError("condition was not reached before timeout")


def enqueue(
    gateway: SqliteDatabaseGateway,
    count: int,
    *,
    resource: ResourceClass = ResourceClass.NETWORK,
) -> list[ArtifactTask]:
    tasks: list[ArtifactTask] = []
    for index in range(count):
        owner = Job(JobId(f"job-{index:05d}"), f"video-{index:05d}", f"Vídeo {index}")
        item = ArtifactTask(
            ArtifactTaskId(f"task-{index:05d}"),
            owner.id,
            PlanSnapshot.from_payload(ArtifactKind.VIDEO, {"index": index}),
            resource_class=resource,
        )
        gateway.create_job(owner, [item])
        tasks.append(item)
    return tasks


class TrackingExecutor:
    def __init__(self, *, release: Event | None = None) -> None:
        self.release = release
        self.started = Event()
        self._lock = Lock()
        self.order: list[str] = []
        self.active = 0
        self.maximum = 0

    def execute(self, task: ArtifactTask, context: ExecutionContext) -> TaskExecutionOutcome:
        with self._lock:
            self.order.append(task.id.value)
            self.active += 1
            self.maximum = max(self.maximum, self.active)
            self.started.set()
        if self.release is not None:
            self.release.wait(timeout=3)
        with self._lock:
            self.active -= 1
        return (
            TaskExecutionOutcome.cancelled()
            if context.is_cancelled()
            else TaskExecutionOutcome.completed()
        )


def scheduler(
    gateway: SqliteDatabaseGateway,
    executor: object,
    *,
    limit: int = 2,
    clock: FakeClock | None = None,
) -> QueueScheduler:
    value = QueueScheduler(
        gateway,
        executor,  # type: ignore[arg-type]
        concurrency=ConcurrencyPolicy(limit=limit),
        clock=clock,
        poll_interval_seconds=0.01,
    )
    value.mark_recovery_complete()
    return value


def test_scheduler_refuses_to_start_before_recovery_barrier(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "barrier.sqlite3")
    gateway.migrate()
    value = QueueScheduler(gateway, TrackingExecutor())
    try:
        with pytest.raises(QueueError) as raised:
            value.start()
        assert raised.value.code is QueueErrorCode.RECOVERY_FAILED
    finally:
        gateway.close()


def test_fifo_with_one_worker_is_deterministic(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "fifo.sqlite3")
    gateway.migrate()
    tasks = enqueue(gateway, 8)
    executor = TrackingExecutor()
    value = scheduler(gateway, executor, limit=1)
    try:
        value.start()
        wait_until(lambda: gateway.queue_progress().completed == 8)
        assert executor.order == [item.id.value for item in tasks]
        assert executor.maximum == 1
    finally:
        assert value.shutdown(timeout_seconds=2)
        gateway.close()


@pytest.mark.parametrize("limit", (2, 4))
def test_scheduler_never_exceeds_configured_concurrency(tmp_path: Path, limit: int) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / f"concurrency-{limit}.sqlite3")
    gateway.migrate()
    enqueue(gateway, limit * 3)
    release = Event()
    executor = TrackingExecutor(release=release)
    value = scheduler(gateway, executor, limit=limit)
    try:
        value.start()
        wait_until(lambda: executor.maximum == limit)
        assert value.snapshot().active_workers == limit
        release.set()
        wait_until(lambda: gateway.queue_progress().completed == limit * 3)
        assert executor.maximum == limit
    finally:
        release.set()
        assert value.shutdown(timeout_seconds=2)
        gateway.close()


def test_heavy_ffmpeg_is_serialized_inside_general_concurrency_four(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "heavy.sqlite3")
    gateway.migrate()
    enqueue(gateway, 6, resource=ResourceClass.FFMPEG_HEAVY)
    executor = TrackingExecutor()
    value = scheduler(gateway, executor, limit=4)
    try:
        value.start()
        wait_until(lambda: gateway.queue_progress().completed == 6)
        assert executor.maximum == 1
    finally:
        assert value.shutdown(timeout_seconds=2)
        gateway.close()


def test_pause_closes_claim_gate_and_resume_continues_pending_tasks(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "pause.sqlite3")
    gateway.migrate()
    enqueue(gateway, 3)
    release = Event()
    executor = TrackingExecutor(release=release)
    value = scheduler(gateway, executor, limit=1)
    try:
        value.start()
        wait_until(lambda: len(executor.order) == 1)
        value.pause()
        assert value.snapshot().paused
        release.set()
        wait_until(lambda: gateway.queue_progress().completed == 1)
        time.sleep(0.04)
        assert len(executor.order) == 1
        value.resume()
        wait_until(lambda: gateway.queue_progress().completed == 3)
        assert executor.order == ["task-00000", "task-00001", "task-00002"]
    finally:
        release.set()
        assert value.shutdown(timeout_seconds=2)
        gateway.close()


def test_runtime_concurrency_change_applies_to_next_slots(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "resize.sqlite3")
    gateway.migrate()
    enqueue(gateway, 8)
    release = Event()
    executor = TrackingExecutor(release=release)
    value = scheduler(gateway, executor, limit=1)
    try:
        value.start()
        wait_until(lambda: executor.maximum == 1)
        value.set_concurrency(4)
        wait_until(lambda: executor.maximum == 4)
        assert value.snapshot().concurrency == 4
        release.set()
        wait_until(lambda: gateway.queue_progress().completed == 8)
    finally:
        release.set()
        assert value.shutdown(timeout_seconds=2)
        gateway.close()


class RetryExecutor:
    def __init__(self, failures: int, code: str = "timeout") -> None:
        self.failures = failures
        self.code = code
        self.calls = 0

    def execute(self, task: ArtifactTask, context: ExecutionContext) -> TaskExecutionOutcome:
        self.calls += 1
        if self.calls <= self.failures:
            return TaskExecutionOutcome.failed(self.code, "falha preservada", external_code="E42")
        return TaskExecutionOutcome.completed("final.bin")


def test_transient_failure_retries_with_fake_clock_then_succeeds(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "retry-success.sqlite3")
    gateway.migrate()
    [item] = enqueue(gateway, 1)
    clock = FakeClock()
    executor = RetryExecutor(1)
    value = scheduler(gateway, executor, limit=1, clock=clock)
    try:
        value.start()
        wait_until(lambda: gateway.get_task(item.id).task.state is ArtifactTaskState.RETRY_WAIT)  # type: ignore[union-attr]
        clock.advance(2)
        value.wake()
        wait_until(lambda: gateway.get_task(item.id).task.state is ArtifactTaskState.COMPLETED)  # type: ignore[union-attr]
        assert executor.calls == 2
        attempts = gateway.list_attempts(item.id)
        assert [entry.error_code for entry in attempts] == ["timeout", None]
        assert attempts[0].external_code == "E42"
    finally:
        assert value.shutdown(timeout_seconds=2)
        gateway.close()


def test_always_failing_task_exhausts_three_attempts_without_loop(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "retry-exhaust.sqlite3")
    gateway.migrate()
    [item] = enqueue(gateway, 1)
    clock = FakeClock()
    executor = RetryExecutor(99)
    value = scheduler(gateway, executor, limit=1, clock=clock)
    try:
        value.start()
        for delay, expected_attempts in ((2, 1), (5, 2)):
            wait_until(
                lambda expected_attempts=expected_attempts: (
                    len(gateway.list_attempts(item.id)) == expected_attempts
                )
            )
            clock.advance(delay)
            value.wake()
        wait_until(lambda: gateway.get_task(item.id).task.state is ArtifactTaskState.FAILED)  # type: ignore[union-attr]
        record = gateway.get_task(item.id)
        assert record is not None and record.task.attempt_count == 3
        assert record.task.error_code == QueueErrorCode.RETRY_EXHAUSTED.value
        assert executor.calls == 3
    finally:
        assert value.shutdown(timeout_seconds=2)
        gateway.close()


def test_permanent_failure_has_no_automatic_retry(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "permanent.sqlite3")
    gateway.migrate()
    [item] = enqueue(gateway, 1)
    executor = RetryExecutor(99, "quality_unavailable")
    value = scheduler(gateway, executor, limit=1)
    try:
        value.start()
        wait_until(lambda: gateway.get_task(item.id).task.state is ArtifactTaskState.FAILED)  # type: ignore[union-attr]
        assert executor.calls == 1
        assert len(gateway.list_attempts(item.id)) == 1
    finally:
        assert value.shutdown(timeout_seconds=2)
        gateway.close()


class DetailedFailureExecutor:
    def __init__(self, technical_detail: str) -> None:
        self.technical_detail = technical_detail

    def execute(self, task: ArtifactTask, context: ExecutionContext) -> TaskExecutionOutcome:
        return TaskExecutionOutcome.failed(
            "quality_unavailable",
            "O yt-dlp não conseguiu obter a mídia planejada.",
            technical_detail=self.technical_detail,
        )


def test_execution_failure_technical_detail_survives_to_the_persisted_task(
    tmp_path: Path,
) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "technical-detail.sqlite3")
    gateway.migrate()
    [item] = enqueue(gateway, 1)
    detail = "ERROR: [youtube] abcdefghijk: Requested format is not available"
    executor = DetailedFailureExecutor(detail)
    value = scheduler(gateway, executor, limit=1)
    try:
        value.start()
        wait_until(lambda: gateway.get_task(item.id).task.state is ArtifactTaskState.FAILED)  # type: ignore[union-attr]
        record = gateway.get_task(item.id)
        assert record is not None
        assert record.task.error_message == "O yt-dlp não conseguiu obter a mídia planejada."
        assert record.technical_detail == detail
    finally:
        assert value.shutdown(timeout_seconds=2)
        gateway.close()


class CancellationExecutor:
    def __init__(self) -> None:
        self.started = Event()
        self.adapter_cancelled = Event()

    def execute(self, task: ArtifactTask, context: ExecutionContext) -> TaskExecutionOutcome:
        context.on_cancel(self.adapter_cancelled.set)
        self.started.set()
        self.adapter_cancelled.wait(timeout=3)
        return TaskExecutionOutcome.cancelled()


def test_cancel_running_task_reaches_adapter_and_converges(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "cancel-active.sqlite3")
    gateway.migrate()
    [item] = enqueue(gateway, 1)
    executor = CancellationExecutor()
    value = scheduler(gateway, executor, limit=1)
    try:
        value.start()
        assert executor.started.wait(timeout=2)
        assert value.cancel_task(item.id)
        assert executor.adapter_cancelled.wait(timeout=2)
        wait_until(lambda: gateway.get_task(item.id).task.state is ArtifactTaskState.CANCELLED)  # type: ignore[union-attr]
        assert gateway.list_attempts(item.id)[0].state.value == "cancelled"
    finally:
        assert value.shutdown(timeout_seconds=2)
        gateway.close()


class UncooperativeExecutor:
    def __init__(self) -> None:
        self.started = Event()
        self.release = Event()

    def execute(self, task: ArtifactTask, context: ExecutionContext) -> TaskExecutionOutcome:
        self.started.set()
        self.release.wait(timeout=3)
        return TaskExecutionOutcome.completed()


def test_shutdown_is_bounded_and_persists_uncooperative_work_as_interrupted(
    tmp_path: Path,
) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "shutdown.sqlite3")
    gateway.migrate()
    [item] = enqueue(gateway, 1)
    executor = UncooperativeExecutor()
    value = scheduler(gateway, executor, limit=1)
    value.start()
    assert executor.started.wait(timeout=2)
    started = time.monotonic()
    assert not value.shutdown(timeout_seconds=0.03)
    assert time.monotonic() - started < 0.5
    record = gateway.get_task(item.id)
    assert record is not None and record.task.state is ArtifactTaskState.INTERRUPTED
    executor.release.set()
    wait_until(lambda: value.snapshot().active_workers == 0)
    gateway.close()


def test_shutdown_classifies_cooperative_cancellation_as_interrupted(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "shutdown-cooperative.sqlite3")
    gateway.migrate()
    [item] = enqueue(gateway, 1)
    executor = CancellationExecutor()
    value = scheduler(gateway, executor, limit=1)
    try:
        value.start()
        assert executor.started.wait(timeout=2)
        assert value.shutdown(timeout_seconds=2)
        record = gateway.get_task(item.id)
        assert record is not None and record.task.state is ArtifactTaskState.INTERRUPTED
        assert gateway.list_attempts(item.id)[0].state is AttemptState.INTERRUPTED
    finally:
        gateway.close()

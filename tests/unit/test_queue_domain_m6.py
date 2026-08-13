from __future__ import annotations

from datetime import UTC, datetime, timedelta
from itertools import product
from typing import Any, cast

import pytest

from noxflow.application.queue_execution import (
    CancellationSignal,
    DispatchingTaskExecutor,
    ExecutionContext,
    ExecutionOutcomeKind,
    TaskExecutionOutcome,
)
from noxflow.application.queue_policy import (
    ConcurrencyPolicy,
    FailureClass,
    RetryPolicy,
)
from noxflow.domain.errors import ValidationError
from noxflow.domain.queue import (
    ArtifactKind,
    ArtifactTask,
    ArtifactTaskId,
    ArtifactTaskState,
    Job,
    JobId,
    JobProgress,
    JobState,
    PlanSnapshot,
    QueueError,
    QueueErrorCode,
    ResourceClass,
    TaskProgress,
    aggregate_job_state,
    manual_retry,
    transition_job,
    transition_task,
    valid_job_transitions,
    valid_task_transitions,
)

NOW = datetime(2026, 8, 12, 12, tzinfo=UTC)


def make_job(state: JobState = JobState.QUEUED) -> Job:
    return Job(JobId("job-stable-1"), "abcdefghijk", "Título", state)


def make_task(
    state: ArtifactTaskState = ArtifactTaskState.PENDING,
    *,
    attempts: int = 0,
    maximum: int = 3,
    due_at: datetime | None = None,
) -> ArtifactTask:
    return ArtifactTask(
        ArtifactTaskId("task-stable-1"),
        JobId("job-stable-1"),
        PlanSnapshot.from_payload(ArtifactKind.VIDEO, {"height": 1080, "title": "Ação 😀"}),
        state,
        ResourceClass.FFMPEG_HEAVY,
        1,
        attempts,
        maximum,
        due_at,
    )


@pytest.mark.parametrize("source,target", tuple(product(JobState, repeat=2)))
def test_every_job_transition_is_explicit(source: JobState, target: JobState) -> None:
    job = make_job(source)
    if target is source or target in valid_job_transitions(source):
        assert transition_job(job, target).state is target
    else:
        with pytest.raises(QueueError) as raised:
            transition_job(job, target)
        assert raised.value.code is QueueErrorCode.STATE_TRANSITION_INVALID


@pytest.mark.parametrize("source,target", tuple(product(ArtifactTaskState, repeat=2)))
def test_every_artifact_transition_is_explicit(
    source: ArtifactTaskState, target: ArtifactTaskState
) -> None:
    due = NOW if source is ArtifactTaskState.RETRY_WAIT else None
    task = make_task(source, due_at=due)
    retry_due = NOW if target is ArtifactTaskState.RETRY_WAIT else None
    if target is source or target in valid_task_transitions(source):
        assert transition_task(task, target, retry_due_at=retry_due).state is target
    else:
        with pytest.raises(QueueError) as raised:
            transition_task(task, target, retry_due_at=retry_due)
        assert raised.value.code is QueueErrorCode.STATE_TRANSITION_INVALID


def test_running_increments_attempt_and_enforces_persisted_budget() -> None:
    running = transition_task(
        make_task(ArtifactTaskState.READY, attempts=2), ArtifactTaskState.RUNNING
    )
    assert running.attempt_count == 3
    with pytest.raises(QueueError) as raised:
        transition_task(make_task(ArtifactTaskState.READY, attempts=3), ArtifactTaskState.RUNNING)
    assert raised.value.code is QueueErrorCode.RETRY_EXHAUSTED


def test_manual_retry_is_explicit_new_cycle_but_preserves_immutable_plan() -> None:
    failed = make_task(ArtifactTaskState.FAILED, attempts=3)
    restarted = manual_retry(failed)
    assert restarted.state is ArtifactTaskState.READY
    assert restarted.attempt_count == 0
    assert restarted.plan is failed.plan
    with pytest.raises(QueueError):
        manual_retry(make_task(ArtifactTaskState.COMPLETED))


@pytest.mark.parametrize(
    ("states", "expected"),
    [
        ((ArtifactTaskState.COMPLETED, ArtifactTaskState.SKIPPED_DUPLICATE), JobState.COMPLETED),
        ((ArtifactTaskState.COMPLETED, ArtifactTaskState.FAILED), JobState.PARTIAL),
        ((ArtifactTaskState.COMPLETED, ArtifactTaskState.CANCELLED), JobState.PARTIAL),
        ((ArtifactTaskState.FAILED,), JobState.FAILED),
        ((ArtifactTaskState.CANCELLED,), JobState.CANCELLED),
        ((ArtifactTaskState.RUNNING, ArtifactTaskState.READY), JobState.RUNNING),
        ((ArtifactTaskState.INTERRUPTED,), JobState.RECOVERING),
        ((ArtifactTaskState.PAUSED,), JobState.PAUSED),
        ((ArtifactTaskState.RETRY_WAIT,), JobState.QUEUED),
    ],
)
def test_multi_artifact_job_aggregation(
    states: tuple[ArtifactTaskState, ...], expected: JobState
) -> None:
    assert aggregate_job_state(states) is expected
    progress = JobProgress.from_states(states)
    assert progress.total_artifacts == len(states)
    assert progress.completed_artifacts == sum(
        state in {ArtifactTaskState.COMPLETED, ArtifactTaskState.SKIPPED_DUPLICATE}
        for state in states
    )


def test_plan_snapshot_is_canonical_unicode_versioned_and_immutable() -> None:
    snapshot = PlanSnapshot.from_payload(
        ArtifactKind.TRANSCRIPT, {"z": 1, "idioma": "pt-BR", "título": "Ação 😀"}, schema_version=2
    )
    assert snapshot.payload_json == '{"idioma":"pt-BR","título":"Ação 😀","z":1}'
    assert snapshot.schema_version == 2
    with pytest.raises(TypeError):
        cast(dict[str, Any], snapshot.payload())["z"] = 2
    with pytest.raises(ValidationError):
        PlanSnapshot(1, ArtifactKind.VIDEO, "[]")
    with pytest.raises(ValidationError):
        PlanSnapshot.from_payload(ArtifactKind.VIDEO, {"bad": object()})


@pytest.mark.parametrize("limit", (1, 2, 4))
def test_general_concurrency_accepts_only_documented_range(limit: int) -> None:
    policy = ConcurrencyPolicy(limit)
    assert policy.limit == limit
    assert policy.can_claim(ResourceClass.NETWORK, running_total=limit - 1, running_heavy_ffmpeg=0)
    assert not policy.can_claim(ResourceClass.NETWORK, running_total=limit, running_heavy_ffmpeg=0)


@pytest.mark.parametrize("limit", (-1, 0, 5, 100, True))
def test_invalid_concurrency_is_rejected(limit: int) -> None:
    with pytest.raises(ValidationError):
        ConcurrencyPolicy(limit)


def test_heavy_ffmpeg_has_an_independent_single_slot() -> None:
    policy = ConcurrencyPolicy(limit=4, heavy_ffmpeg_limit=1)
    assert policy.can_claim(ResourceClass.FFMPEG_HEAVY, running_total=0, running_heavy_ffmpeg=0)
    assert not policy.can_claim(ResourceClass.FFMPEG_HEAVY, running_total=1, running_heavy_ffmpeg=1)
    assert policy.can_claim(ResourceClass.NETWORK, running_total=1, running_heavy_ffmpeg=1)


@pytest.mark.parametrize(
    ("code", "failure_class"),
    [
        ("timeout", FailureClass.TRANSIENT),
        ("http_503", FailureClass.TRANSIENT),
        ("private_video", FailureClass.PERMANENT),
        ("disk_full", FailureClass.PERMANENT),
        ("permission_denied", FailureClass.PERMANENT),
        ("drm", FailureClass.PERMANENT),
        (QueueErrorCode.QUEUE_CANCELLED, FailureClass.CANCELLED),
        (QueueErrorCode.INTERRUPTED, FailureClass.INTERRUPTED),
    ],
)
def test_retry_policy_classifies_transient_and_permanent_errors(
    code: str | QueueErrorCode, failure_class: FailureClass
) -> None:
    assert RetryPolicy().classify(code) is failure_class


def test_retry_policy_uses_fake_clock_two_five_seconds_then_exhausts() -> None:
    policy = RetryPolicy()
    first = policy.decide(attempt_number=1, error_code="timeout", now=NOW)
    second = policy.decide(attempt_number=2, error_code="http_503", now=NOW)
    exhausted = policy.decide(attempt_number=3, error_code="timeout", now=NOW)
    assert first.due_at == NOW + timedelta(seconds=2)
    assert second.due_at == NOW + timedelta(seconds=5)
    assert exhausted.due_at is None
    assert exhausted.terminal_error is QueueErrorCode.RETRY_EXHAUSTED


def test_progress_is_real_non_regressing_and_resets_only_for_new_attempt() -> None:
    first = TaskProgress(1, 40, 100, 20.0, 3.0)
    assert first.fraction == 0.4
    assert first.advance(TaskProgress(1, 60, 100)).completed_bytes == 60
    with pytest.raises(ValidationError):
        first.advance(TaskProgress(1, 39, 100))
    assert first.advance(TaskProgress(2, 1, 100)).attempt == 2


def test_cancellation_signal_is_idempotent_and_late_registration_fires() -> None:
    signal = CancellationSignal()
    calls: list[str] = []
    signal.register(lambda: calls.append("first"))
    signal.cancel()
    signal.cancel()
    signal.register(lambda: calls.append("late"))
    assert signal.is_cancelled()
    assert calls == ["first", "late"]


def test_dispatcher_keeps_artifact_execution_behind_typed_boundary() -> None:
    observed: list[ArtifactTaskId] = []

    def execute(task: ArtifactTask, context: ExecutionContext) -> TaskExecutionOutcome:
        observed.append(task.id)
        context.progress(completed_bytes=1, total_bytes=1)
        return TaskExecutionOutcome.completed("downloads/video.mp4")

    progress: list[TaskProgress] = []
    context = ExecutionContext(1, "token", CancellationSignal(), progress.append)
    outcome = DispatchingTaskExecutor({ArtifactKind.VIDEO: execute}).execute(make_task(), context)
    assert outcome.kind is ExecutionOutcomeKind.COMPLETED
    assert observed == [ArtifactTaskId("task-stable-1")]
    assert progress == [TaskProgress(1, 1, 1)]

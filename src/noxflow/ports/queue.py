"""Persistence boundary for the bounded, restart-safe M6 queue."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Protocol

from noxflow.domain.queue import (
    ArtifactTask,
    ArtifactTaskId,
    ArtifactTaskState,
    Job,
    JobId,
    JobState,
    QueueProgress,
    RecoveryAction,
    ResourceClass,
    TaskProgress,
)


class AttemptState(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


@dataclass(frozen=True, slots=True)
class QueueJobRecord:
    job: Job
    plan_version: int
    plan_json: str
    error_code: str | None
    error_message: str | None
    recovery_required: bool
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class ArtifactTaskRecord:
    task: ArtifactTask
    artifact_identity: str | None
    execution_token: str | None
    worker_id: str | None
    progress: TaskProgress | None
    relative_path: str | None
    staging_path: str | None
    external_code: str | None
    recovery_decision: str | None
    technical_detail: str | None
    created_at: datetime
    updated_at: datetime
    started_at: datetime | None = None
    completed_at: datetime | None = None


@dataclass(frozen=True, slots=True)
class QueueTaskSummary:
    record: ArtifactTaskRecord
    job_title: str
    completed_artifacts: int
    total_artifacts: int


@dataclass(frozen=True, slots=True)
class TaskAttemptRecord:
    id: str
    task_id: ArtifactTaskId
    attempt_number: int
    state: AttemptState
    execution_token: str
    worker_id: str | None
    started_at: datetime
    completed_at: datetime | None = None
    error_code: str | None = None
    error_message: str | None = None
    external_code: str | None = None


@dataclass(frozen=True, slots=True)
class ClaimedTask:
    task: ArtifactTaskRecord
    attempt: TaskAttemptRecord


@dataclass(frozen=True, slots=True)
class RecoveryCandidate:
    job: QueueJobRecord
    task: ArtifactTaskRecord
    attempts: tuple[TaskAttemptRecord, ...]


class QueueRepository(Protocol):
    """Every method owns a short transaction or a fresh read connection."""

    def create_job(
        self,
        job: Job,
        tasks: Sequence[ArtifactTask],
        *,
        plan_version: int = 1,
        plan_json: str = "{}",
        artifact_identities: Sequence[str | None] | None = None,
    ) -> QueueJobRecord: ...

    def get_job(self, job_id: JobId) -> QueueJobRecord | None: ...

    def get_task(self, task_id: ArtifactTaskId) -> ArtifactTaskRecord | None: ...

    def list_jobs(self, *, offset: int = 0, limit: int = 200) -> tuple[QueueJobRecord, ...]: ...

    def list_tasks(
        self,
        *,
        job_id: JobId | None = None,
        offset: int = 0,
        limit: int = 500,
    ) -> tuple[ArtifactTaskRecord, ...]: ...

    def list_task_summaries(
        self, *, offset: int = 0, limit: int = 200
    ) -> tuple[QueueTaskSummary, ...]: ...

    def list_attempts(self, task_id: ArtifactTaskId) -> tuple[TaskAttemptRecord, ...]: ...

    def queue_progress(self) -> QueueProgress: ...

    def claim_next_task(
        self,
        *,
        now: datetime,
        worker_id: str,
        allowed_resources: frozenset[ResourceClass] | None = None,
    ) -> ClaimedTask | None: ...

    def transition_task(
        self,
        task_id: ArtifactTaskId,
        *,
        expected: frozenset[ArtifactTaskState],
        target: ArtifactTaskState,
        now: datetime,
        execution_token: str | None = None,
        retry_due_at: datetime | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        external_code: str | None = None,
        relative_path: str | None = None,
        staging_path: str | None = None,
    ) -> ArtifactTaskRecord | None: ...

    def transition_job(
        self,
        job_id: JobId,
        *,
        expected: frozenset[JobState],
        target: JobState,
        now: datetime,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> QueueJobRecord | None: ...

    def finish_attempt(
        self,
        task_id: ArtifactTaskId,
        *,
        execution_token: str,
        state: AttemptState,
        now: datetime,
        error_code: str | None = None,
        error_message: str | None = None,
        external_code: str | None = None,
    ) -> TaskAttemptRecord | None: ...

    def finish_task_attempt(
        self,
        task_id: ArtifactTaskId,
        *,
        execution_token: str,
        target: ArtifactTaskState,
        attempt_state: AttemptState,
        now: datetime,
        retry_due_at: datetime | None = None,
        error_code: str | None = None,
        error_message: str | None = None,
        external_code: str | None = None,
        technical_detail: str | None = None,
        attempt_error_code: str | None = None,
        attempt_error_message: str | None = None,
        attempt_external_code: str | None = None,
        attempt_technical_detail: str | None = None,
        relative_path: str | None = None,
    ) -> ArtifactTaskRecord | None: ...

    def update_progress(
        self,
        task_id: ArtifactTaskId,
        *,
        execution_token: str,
        progress: TaskProgress,
        now: datetime,
    ) -> ArtifactTaskRecord | None: ...

    def release_due_retries(self, *, now: datetime) -> int: ...

    def cancel_task(self, task_id: ArtifactTaskId, *, now: datetime) -> bool: ...

    def cancel_job(self, job_id: JobId, *, now: datetime) -> int: ...

    def cancel_all(self, *, now: datetime) -> int: ...

    def manual_retry(self, task_id: ArtifactTaskId, *, now: datetime) -> bool: ...

    def interrupt_abandoned(self, *, now: datetime) -> int: ...

    def list_recovery_candidates(
        self, *, offset: int = 0, limit: int = 500
    ) -> tuple[RecoveryCandidate, ...]: ...

    def set_recovery_decision(
        self,
        task_id: ArtifactTaskId,
        *,
        action: RecoveryAction,
        now: datetime,
    ) -> ArtifactTaskRecord | None: ...

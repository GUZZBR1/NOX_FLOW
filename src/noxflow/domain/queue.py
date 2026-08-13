"""Framework-free queue state, identity, progress, and event models for M6."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from enum import StrEnum
from math import isfinite
from types import MappingProxyType
from typing import Any, Self
from uuid import uuid4

from noxflow.domain.errors import NoxFlowError, ValidationError


class JobState(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    PAUSING = "pausing"
    PAUSED = "paused"
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"
    CANCELLED = "cancelled"
    RECOVERING = "recovering"


class ArtifactTaskState(StrEnum):
    PENDING = "pending"
    READY = "ready"
    RUNNING = "running"
    RETRY_WAIT = "retry_wait"
    PAUSED = "paused"
    COMPLETED = "completed"
    SKIPPED_DUPLICATE = "skipped_duplicate"
    FAILED = "failed"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


class ArtifactKind(StrEnum):
    TRANSCRIPT = "transcript"
    VIDEO = "video"
    AUDIO = "audio"


class ResourceClass(StrEnum):
    NETWORK = "network"
    FFMPEG_LIGHT = "ffmpeg_light"
    FFMPEG_HEAVY = "ffmpeg_heavy"
    FILESYSTEM = "filesystem"


class RecoveryAction(StrEnum):
    RESUME = "resume"
    RESTART = "restart"
    CANCEL = "cancel"


class QueueErrorCode(StrEnum):
    QUEUE_PAUSED = "queue_paused"
    QUEUE_CANCELLED = "queue_cancelled"
    RETRY_EXHAUSTED = "retry_exhausted"
    INTERRUPTED = "interrupted"
    RECOVERY_FAILED = "recovery_failed"
    STATE_TRANSITION_INVALID = "state_transition_invalid"
    SCHEDULER_STOPPED = "scheduler_stopped"


class QueueError(NoxFlowError):
    """Typed queue failure safe to map at application boundaries."""

    def __init__(
        self,
        code: QueueErrorCode,
        user_message: str,
        *,
        technical_detail: str | None = None,
    ) -> None:
        super().__init__(user_message)
        self.code = code
        self.user_message = user_message
        self.technical_detail = technical_detail


@dataclass(frozen=True, slots=True)
class JobId:
    value: str

    def __post_init__(self) -> None:
        _validate_stable_id(self.value, "job")

    @classmethod
    def new(cls) -> Self:
        return cls(uuid4().hex)

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class ArtifactTaskId:
    value: str

    def __post_init__(self) -> None:
        _validate_stable_id(self.value, "subtarefa")

    @classmethod
    def new(cls) -> Self:
        return cls(uuid4().hex)

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True, slots=True)
class PlanSnapshot:
    """Versioned, canonical JSON snapshot independent from Python object identity."""

    schema_version: int
    artifact_kind: ArtifactKind
    payload_json: str

    def __post_init__(self) -> None:
        if isinstance(self.schema_version, bool) or self.schema_version < 1:
            raise ValidationError("versão do plano da fila inválida")
        if not isinstance(self.artifact_kind, ArtifactKind):
            raise ValidationError("tipo de artefato da fila inválido")
        payload = _load_payload(self.payload_json)
        object.__setattr__(self, "payload_json", _canonical_json(payload))

    @classmethod
    def from_payload(
        cls,
        artifact_kind: ArtifactKind,
        payload: Mapping[str, Any],
        *,
        schema_version: int = 1,
    ) -> Self:
        return cls(schema_version, artifact_kind, _canonical_json(payload))

    def payload(self) -> Mapping[str, Any]:
        return MappingProxyType(_load_payload(self.payload_json))


@dataclass(frozen=True, slots=True)
class ArtifactTask:
    id: ArtifactTaskId
    job_id: JobId
    plan: PlanSnapshot
    state: ArtifactTaskState = ArtifactTaskState.PENDING
    resource_class: ResourceClass = ResourceClass.NETWORK
    queue_sequence: int = 0
    attempt_count: int = 0
    max_attempts: int = 3
    retry_due_at: datetime | None = None
    error_code: str | None = None
    error_message: str | None = None

    def __post_init__(self) -> None:
        if self.plan.artifact_kind is not self.artifact_kind:
            raise ValidationError("plano e subtarefa possuem tipos de artefato diferentes")
        if isinstance(self.queue_sequence, bool) or self.queue_sequence < 0:
            raise ValidationError("ordem da subtarefa inválida")
        if isinstance(self.attempt_count, bool) or self.attempt_count < 0:
            raise ValidationError("contador de tentativas inválido")
        if isinstance(self.max_attempts, bool) or self.max_attempts < 1:
            raise ValidationError("limite de tentativas inválido")
        if self.attempt_count > self.max_attempts:
            raise ValidationError("contador excede o limite de tentativas")
        if self.retry_due_at is not None and self.retry_due_at.tzinfo is None:
            raise ValidationError("prazo de retry deve possuir fuso horário")
        if self.state is ArtifactTaskState.RETRY_WAIT and self.retry_due_at is None:
            raise ValidationError("subtarefa em espera de retry sem prazo")
        if self.state is not ArtifactTaskState.RETRY_WAIT and self.retry_due_at is not None:
            raise ValidationError("prazo de retry presente fora do estado de espera")

    @property
    def artifact_kind(self) -> ArtifactKind:
        return self.plan.artifact_kind


@dataclass(frozen=True, slots=True)
class Job:
    id: JobId
    video_id: str
    title: str
    state: JobState = JobState.QUEUED
    queue_sequence: int = 0

    def __post_init__(self) -> None:
        if not self.video_id.strip() or not self.title.strip():
            raise ValidationError("job sem vídeo ou título válido")
        if isinstance(self.queue_sequence, bool) or self.queue_sequence < 0:
            raise ValidationError("ordem do job inválida")


_JOB_TRANSITIONS: Mapping[JobState, frozenset[JobState]] = {
    JobState.QUEUED: frozenset(
        {JobState.RUNNING, JobState.PAUSED, JobState.CANCELLED, JobState.RECOVERING}
    ),
    JobState.RUNNING: frozenset(
        {
            JobState.PAUSING,
            JobState.COMPLETED,
            JobState.PARTIAL,
            JobState.FAILED,
            JobState.CANCELLED,
            JobState.RECOVERING,
        }
    ),
    JobState.PAUSING: frozenset(
        {JobState.PAUSED, JobState.RUNNING, JobState.CANCELLED, JobState.RECOVERING}
    ),
    JobState.PAUSED: frozenset({JobState.QUEUED, JobState.CANCELLED, JobState.RECOVERING}),
    JobState.COMPLETED: frozenset(),
    JobState.PARTIAL: frozenset({JobState.QUEUED}),
    JobState.FAILED: frozenset({JobState.QUEUED}),
    JobState.CANCELLED: frozenset(),
    JobState.RECOVERING: frozenset(
        {
            JobState.QUEUED,
            JobState.PAUSED,
            JobState.COMPLETED,
            JobState.PARTIAL,
            JobState.FAILED,
            JobState.CANCELLED,
        }
    ),
}

_TASK_TRANSITIONS: Mapping[ArtifactTaskState, frozenset[ArtifactTaskState]] = {
    ArtifactTaskState.PENDING: frozenset(
        {
            ArtifactTaskState.READY,
            ArtifactTaskState.RUNNING,
            ArtifactTaskState.PAUSED,
            ArtifactTaskState.SKIPPED_DUPLICATE,
            ArtifactTaskState.CANCELLED,
        }
    ),
    ArtifactTaskState.READY: frozenset(
        {
            ArtifactTaskState.RUNNING,
            ArtifactTaskState.PAUSED,
            ArtifactTaskState.SKIPPED_DUPLICATE,
            ArtifactTaskState.CANCELLED,
        }
    ),
    ArtifactTaskState.RUNNING: frozenset(
        {
            ArtifactTaskState.COMPLETED,
            ArtifactTaskState.SKIPPED_DUPLICATE,
            ArtifactTaskState.RETRY_WAIT,
            ArtifactTaskState.FAILED,
            ArtifactTaskState.CANCELLED,
            ArtifactTaskState.INTERRUPTED,
        }
    ),
    ArtifactTaskState.RETRY_WAIT: frozenset(
        {
            ArtifactTaskState.READY,
            ArtifactTaskState.PAUSED,
            ArtifactTaskState.CANCELLED,
            ArtifactTaskState.INTERRUPTED,
        }
    ),
    ArtifactTaskState.PAUSED: frozenset({ArtifactTaskState.READY, ArtifactTaskState.CANCELLED}),
    ArtifactTaskState.COMPLETED: frozenset(),
    ArtifactTaskState.SKIPPED_DUPLICATE: frozenset(),
    ArtifactTaskState.FAILED: frozenset({ArtifactTaskState.READY}),
    ArtifactTaskState.CANCELLED: frozenset(),
    ArtifactTaskState.INTERRUPTED: frozenset(
        {
            ArtifactTaskState.READY,
            ArtifactTaskState.COMPLETED,
            ArtifactTaskState.SKIPPED_DUPLICATE,
            ArtifactTaskState.FAILED,
            ArtifactTaskState.CANCELLED,
        }
    ),
}


def valid_job_transitions(state: JobState) -> frozenset[JobState]:
    return _JOB_TRANSITIONS[state]


def valid_task_transitions(state: ArtifactTaskState) -> frozenset[ArtifactTaskState]:
    return _TASK_TRANSITIONS[state]


def transition_job(job: Job, target: JobState) -> Job:
    if target is job.state:
        return job
    if target not in valid_job_transitions(job.state):
        raise _transition_error("job", job.state, target)
    return replace(job, state=target)


def transition_task(
    task: ArtifactTask,
    target: ArtifactTaskState,
    *,
    retry_due_at: datetime | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
) -> ArtifactTask:
    if target is task.state:
        return task
    if target not in valid_task_transitions(task.state):
        raise _transition_error("subtarefa", task.state, target)
    attempt_count = task.attempt_count
    if target is ArtifactTaskState.RUNNING:
        if attempt_count >= task.max_attempts:
            raise QueueError(
                QueueErrorCode.RETRY_EXHAUSTED,
                "A subtarefa esgotou o limite de tentativas.",
                technical_detail=f"attempts={attempt_count}; max={task.max_attempts}",
            )
        attempt_count += 1
    due_at = retry_due_at if target is ArtifactTaskState.RETRY_WAIT else None
    return replace(
        task,
        state=target,
        attempt_count=attempt_count,
        retry_due_at=due_at,
        error_code=error_code,
        error_message=error_message,
    )


def manual_retry(task: ArtifactTask) -> ArtifactTask:
    """Start a deliberate new retry cycle after a terminal failure."""
    if task.state is not ArtifactTaskState.FAILED:
        raise _transition_error("subtarefa", task.state, ArtifactTaskState.READY)
    return replace(
        task,
        state=ArtifactTaskState.READY,
        attempt_count=0,
        retry_due_at=None,
        error_code=None,
        error_message=None,
    )


_SUCCESS_TASK_STATES = frozenset({ArtifactTaskState.COMPLETED, ArtifactTaskState.SKIPPED_DUPLICATE})


def aggregate_job_state(tasks: Iterable[ArtifactTaskState]) -> JobState:
    """Derive a defensible job state without inventing artifact weights."""
    states = tuple(tasks)
    if not states:
        return JobState.QUEUED
    state_set = frozenset(states)
    if state_set <= _SUCCESS_TASK_STATES:
        return JobState.COMPLETED
    if ArtifactTaskState.RUNNING in state_set:
        return JobState.RUNNING
    if ArtifactTaskState.INTERRUPTED in state_set:
        return JobState.RECOVERING
    if ArtifactTaskState.PAUSED in state_set:
        return JobState.PAUSED
    active = {
        ArtifactTaskState.PENDING,
        ArtifactTaskState.READY,
        ArtifactTaskState.RETRY_WAIT,
    }
    if state_set & active:
        return JobState.QUEUED
    has_success = bool(state_set & _SUCCESS_TASK_STATES)
    if has_success:
        return JobState.PARTIAL
    if state_set == {ArtifactTaskState.CANCELLED}:
        return JobState.CANCELLED
    if ArtifactTaskState.FAILED in state_set:
        return JobState.FAILED
    return JobState.CANCELLED


@dataclass(frozen=True, slots=True)
class TaskProgress:
    attempt: int
    completed_bytes: int | None = None
    total_bytes: int | None = None
    speed_bytes_per_second: float | None = None
    eta_seconds: float | None = None

    def __post_init__(self) -> None:
        if isinstance(self.attempt, bool) or self.attempt < 1:
            raise ValidationError("número da tentativa inválido")
        for name in ("completed_bytes", "total_bytes"):
            value = getattr(self, name)
            if value is not None and (isinstance(value, bool) or value < 0):
                raise ValidationError(f"{name} inválido")
        for name in ("speed_bytes_per_second", "eta_seconds"):
            value = getattr(self, name)
            if value is not None and (isinstance(value, bool) or not isfinite(value) or value < 0):
                raise ValidationError(f"{name} inválido")
        if self.total_bytes == 0:
            raise ValidationError("total de bytes não pode ser zero")

    @property
    def fraction(self) -> float | None:
        if self.completed_bytes is None or self.total_bytes is None:
            return None
        return min(self.completed_bytes / self.total_bytes, 1.0)

    def advance(self, newer: TaskProgress) -> TaskProgress:
        if newer.attempt < self.attempt:
            raise ValidationError("progresso não pode retornar a uma tentativa anterior")
        if newer.attempt > self.attempt:
            return newer
        if (
            self.completed_bytes is not None
            and newer.completed_bytes is not None
            and newer.completed_bytes < self.completed_bytes
        ):
            raise ValidationError("progresso em bytes não pode regredir na mesma tentativa")
        old_fraction = self.fraction
        new_fraction = newer.fraction
        if old_fraction is not None and new_fraction is not None and new_fraction < old_fraction:
            raise ValidationError("percentual não pode regredir na mesma tentativa")
        return newer


@dataclass(frozen=True, slots=True)
class JobProgress:
    completed_artifacts: int
    total_artifacts: int

    def __post_init__(self) -> None:
        if self.total_artifacts < 0 or not 0 <= self.completed_artifacts <= self.total_artifacts:
            raise ValidationError("progresso agregado do job inválido")

    @classmethod
    def from_states(cls, states: Iterable[ArtifactTaskState]) -> Self:
        values = tuple(states)
        completed = sum(state in _SUCCESS_TASK_STATES for state in values)
        return cls(completed, len(values))


@dataclass(frozen=True, slots=True)
class QueueProgress:
    pending: int
    running: int
    completed: int
    failed: int
    cancelled: int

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
            raise ValidationError("contadores da fila inválidos")


class QueueEventKind(StrEnum):
    STATE_CHANGED = "state_changed"
    PROGRESS_CHANGED = "progress_changed"
    ATTEMPT_STARTED = "attempt_started"
    ATTEMPT_FINISHED = "attempt_finished"


@dataclass(frozen=True, slots=True)
class QueueEvent:
    kind: QueueEventKind
    occurred_at: datetime
    job_id: JobId
    task_id: ArtifactTaskId | None = None
    state_from: str | None = None
    state_to: str | None = None
    attempt: int | None = None
    error_code: str | None = None

    def __post_init__(self) -> None:
        if self.occurred_at.tzinfo is None:
            raise ValidationError("evento da fila deve possuir fuso horário")
        if self.attempt is not None and (isinstance(self.attempt, bool) or self.attempt < 1):
            raise ValidationError("tentativa do evento inválida")


def _validate_stable_id(value: str, label: str) -> None:
    if not value.strip() or len(value) > 128 or any(char.isspace() for char in value):
        raise ValidationError(f"identificador de {label} inválido")


def _load_payload(value: str) -> dict[str, Any]:
    try:
        payload = json.loads(value, parse_constant=_reject_non_finite_json)
    except (TypeError, ValueError) as exc:
        raise ValidationError("snapshot do plano não contém JSON válido") from exc
    if not isinstance(payload, dict):
        raise ValidationError("snapshot do plano deve ser um objeto JSON")
    return payload


def _canonical_json(payload: Mapping[str, Any]) -> str:
    try:
        encoded = json.dumps(
            dict(payload),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ValidationError("snapshot do plano contém valores não serializáveis") from exc
    return encoded


def _reject_non_finite_json(value: str) -> None:
    raise ValueError(f"constante JSON não finita: {value}")


def _transition_error(kind: str, source: StrEnum, target: StrEnum) -> QueueError:
    return QueueError(
        QueueErrorCode.STATE_TRANSITION_INVALID,
        f"Transição de estado inválida para {kind}.",
        technical_detail=f"{source.value} -> {target.value}",
    )

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text

from noxflow.adapters.database.gateway import SqliteDatabaseGateway
from noxflow.domain.errors import PersistenceError, ValidationError
from noxflow.domain.queue import (
    ArtifactKind,
    ArtifactTask,
    ArtifactTaskId,
    ArtifactTaskState,
    Job,
    JobId,
    JobState,
    PlanSnapshot,
    RecoveryAction,
    ResourceClass,
    TaskProgress,
)
from noxflow.ports.queue import AttemptState, ClaimedTask

NOW = datetime(2026, 8, 12, 12, tzinfo=UTC)


def job(number: int, *, title: str | None = None) -> Job:
    return Job(JobId(f"job-{number}"), f"video-{number}", title or f"Vídeo {number}")


def task(
    owner: Job,
    number: int,
    *,
    kind: ArtifactKind = ArtifactKind.VIDEO,
    resource: ResourceClass = ResourceClass.NETWORK,
    maximum: int = 3,
) -> ArtifactTask:
    return ArtifactTask(
        ArtifactTaskId(f"task-{owner.id.value}-{number}"),
        owner.id,
        PlanSnapshot.from_payload(kind, {"video_id": owner.video_id, "value": number}),
        resource_class=resource,
        queue_sequence=number,
        max_attempts=maximum,
    )


def open_queue(path: Path) -> SqliteDatabaseGateway:
    gateway = SqliteDatabaseGateway(path)
    assert gateway.migrate() == "0005_queue_technical_detail"
    return gateway


def finish(
    gateway: SqliteDatabaseGateway,
    claimed: ClaimedTask,
    state: ArtifactTaskState,
    attempt_state: AttemptState,
    *,
    due: datetime | None = None,
) -> None:
    claim = claimed
    record = gateway.finish_task_attempt(
        claim.task.task.id,
        execution_token=claim.attempt.execution_token,
        target=state,
        attempt_state=attempt_state,
        now=NOW,
        retry_due_at=due,
        error_code="timeout" if state is not ArtifactTaskState.COMPLETED else None,
        error_message="tempo esgotado" if state is not ArtifactTaskState.COMPLETED else None,
    )
    assert record is not None


def test_m6_schema_head_contains_queue_tables_constraints_and_indexes(tmp_path: Path) -> None:
    gateway = open_queue(tmp_path / "schema.sqlite3")
    try:
        inspector = inspect(gateway.engine)
        assert "artifact_tasks" in inspector.get_table_names()
        assert {index["name"] for index in inspector.get_indexes("artifact_tasks")} >= {
            "ix_artifact_tasks_job_status",
            "ix_artifact_tasks_status_retry",
            "ix_artifact_tasks_identity_status",
            "uq_artifact_tasks_running_identity",
        }
        assert inspector.get_foreign_keys("artifact_tasks")
        assert inspector.get_foreign_keys("attempts")
        diagnostic = gateway.diagnose()
        assert diagnostic.revision == "0005_queue_technical_detail"
        assert diagnostic.schema_version == 5
    finally:
        gateway.close()


def test_jobs_tasks_and_plan_snapshots_survive_restart_in_fifo_order(tmp_path: Path) -> None:
    path = tmp_path / "persistent.sqlite3"
    gateway = open_queue(path)
    jobs = [job(index) for index in range(1, 4)]
    try:
        for item in jobs:
            gateway.create_job(
                item,
                [task(item, 1)],
                plan_version=2,
                plan_json='{"concurrency":2,"profile":"compatibility"}',
            )
    finally:
        gateway.close()

    reopened = open_queue(path)
    try:
        records = reopened.list_jobs(limit=10)
        assert [record.job.id for record in records] == [item.id for item in jobs]
        assert [record.plan_version for record in records] == [2, 2, 2]
        assert all(
            record.plan_json == '{"concurrency":2,"profile":"compatibility"}' for record in records
        )
        claims = [reopened.claim_next_task(now=NOW, worker_id="fifo") for _ in jobs]
        assert [claim.task.task.job_id for claim in claims if claim is not None] == [
            item.id for item in jobs
        ]
    finally:
        reopened.close()


def test_multi_artifact_results_are_independent_and_aggregate_partial(tmp_path: Path) -> None:
    gateway = open_queue(tmp_path / "partial.sqlite3")
    owner = job(1)
    tasks = [
        task(owner, 1, kind=ArtifactKind.VIDEO),
        task(owner, 2, kind=ArtifactKind.AUDIO),
        task(owner, 3, kind=ArtifactKind.TRANSCRIPT),
    ]
    try:
        gateway.create_job(owner, tasks)
        first = gateway.claim_next_task(now=NOW, worker_id="one")
        assert first is not None
        finish(gateway, first, ArtifactTaskState.COMPLETED, AttemptState.SUCCEEDED)
        second = gateway.claim_next_task(now=NOW, worker_id="two")
        assert second is not None
        finish(gateway, second, ArtifactTaskState.FAILED, AttemptState.FAILED)
        third = gateway.claim_next_task(now=NOW, worker_id="three")
        assert third is not None
        record = gateway.finish_task_attempt(
            third.task.task.id,
            execution_token=third.attempt.execution_token,
            target=ArtifactTaskState.SKIPPED_DUPLICATE,
            attempt_state=AttemptState.SUCCEEDED,
            now=NOW,
            relative_path="Transcrições/existente.srt",
        )
        assert record is not None
        assert gateway.get_job(owner.id).job.state is JobState.PARTIAL  # type: ignore[union-attr]
        assert [entry.task.state for entry in gateway.list_tasks(job_id=owner.id)] == [
            ArtifactTaskState.COMPLETED,
            ArtifactTaskState.FAILED,
            ArtifactTaskState.SKIPPED_DUPLICATE,
        ]
    finally:
        gateway.close()


def test_attempt_history_retry_wait_backoff_release_and_manual_retry_persist(
    tmp_path: Path,
) -> None:
    path = tmp_path / "retry.sqlite3"
    gateway = open_queue(path)
    owner = job(1)
    item = task(owner, 1, maximum=2)
    try:
        gateway.create_job(owner, [item])
        first = gateway.claim_next_task(now=NOW, worker_id="retry-1")
        assert first is not None
        finish(
            gateway,
            first,
            ArtifactTaskState.RETRY_WAIT,
            AttemptState.FAILED,
            due=NOW + timedelta(seconds=2),
        )
        assert gateway.claim_next_task(now=NOW, worker_id="too-early") is None
        assert gateway.release_due_retries(now=NOW + timedelta(seconds=1)) == 0
        assert gateway.release_due_retries(now=NOW + timedelta(seconds=2)) == 1
        second = gateway.claim_next_task(now=NOW + timedelta(seconds=2), worker_id="retry-2")
        assert second is not None and second.attempt.attempt_number == 2
        finish(gateway, second, ArtifactTaskState.FAILED, AttemptState.FAILED)
        attempts = gateway.list_attempts(item.id)
        assert [entry.attempt_number for entry in attempts] == [1, 2]
        assert [entry.state for entry in attempts] == [AttemptState.FAILED, AttemptState.FAILED]
        assert all(entry.error_code == "timeout" for entry in attempts)
    finally:
        gateway.close()

    reopened = open_queue(path)
    try:
        persisted = reopened.get_task(item.id)
        assert persisted is not None and persisted.task.attempt_count == 2
        assert reopened.manual_retry(item.id, now=NOW + timedelta(minutes=1))
        reset = reopened.get_task(item.id)
        assert reset is not None and reset.task.state is ArtifactTaskState.READY
        assert reset.task.attempt_count == 0
        assert len(reopened.list_attempts(item.id)) == 2

        retried = reopened.claim_next_task(now=NOW + timedelta(minutes=1), worker_id="manual-retry")
        assert retried is not None
        assert retried.task.task.attempt_count == 1
        assert retried.attempt.attempt_number == 3
        finish(reopened, retried, ArtifactTaskState.COMPLETED, AttemptState.SUCCEEDED)
        assert [entry.attempt_number for entry in reopened.list_attempts(item.id)] == [1, 2, 3]
    finally:
        reopened.close()


def test_progress_rejects_regression_old_attempt_and_stale_execution_token(tmp_path: Path) -> None:
    gateway = open_queue(tmp_path / "progress.sqlite3")
    owner = job(1)
    item = task(owner, 1)
    try:
        gateway.create_job(owner, [item])
        claim = gateway.claim_next_task(now=NOW, worker_id="progress")
        assert claim is not None
        assert (
            gateway.update_progress(
                item.id,
                execution_token=claim.attempt.execution_token,
                progress=TaskProgress(1, 50, 100, 10.0, 5.0),
                now=NOW,
            )
            is not None
        )
        with pytest.raises(ValidationError):
            gateway.update_progress(
                item.id,
                execution_token=claim.attempt.execution_token,
                progress=TaskProgress(1, 49, 100),
                now=NOW,
            )
        assert (
            gateway.update_progress(
                item.id,
                execution_token="stale-token",
                progress=TaskProgress(1, 99, 100),
                now=NOW,
            )
            is None
        )
    finally:
        gateway.close()


def test_duplicate_identity_is_serialized_between_concurrent_claims(tmp_path: Path) -> None:
    gateway = open_queue(tmp_path / "duplicate.sqlite3")
    first_job, second_job = job(1), job(2)
    try:
        gateway.create_job(first_job, [task(first_job, 1)], artifact_identities=["same-artifact"])
        gateway.create_job(second_job, [task(second_job, 1)], artifact_identities=["same-artifact"])
        first = gateway.claim_next_task(now=NOW, worker_id="one")
        assert first is not None
        assert gateway.claim_next_task(now=NOW, worker_id="two") is None
        finish(gateway, first, ArtifactTaskState.COMPLETED, AttemptState.SUCCEEDED)
        assert gateway.claim_next_task(now=NOW, worker_id="two") is not None
    finally:
        gateway.close()


def test_cancel_task_job_and_all_preserve_completed_artifacts(tmp_path: Path) -> None:
    gateway = open_queue(tmp_path / "cancel.sqlite3")
    one, two = job(1), job(2)
    first, second = task(one, 1), task(one, 2)
    other = task(two, 1)
    try:
        gateway.create_job(one, [first, second])
        gateway.create_job(two, [other])
        claim = gateway.claim_next_task(now=NOW, worker_id="complete")
        assert claim is not None
        finish(gateway, claim, ArtifactTaskState.COMPLETED, AttemptState.SUCCEEDED)
        assert gateway.cancel_task(second.id, now=NOW)
        assert gateway.get_task(first.id).task.state is ArtifactTaskState.COMPLETED  # type: ignore[union-attr]
        assert gateway.get_task(second.id).task.state is ArtifactTaskState.CANCELLED  # type: ignore[union-attr]
        assert gateway.get_task(other.id).task.state is ArtifactTaskState.PENDING  # type: ignore[union-attr]
        assert gateway.cancel_all(now=NOW) == 1
        assert gateway.get_task(first.id).task.state is ArtifactTaskState.COMPLETED  # type: ignore[union-attr]
    finally:
        gateway.close()


def test_crash_detection_and_recovery_decisions_are_persistent_and_idempotent(
    tmp_path: Path,
) -> None:
    gateway = open_queue(tmp_path / "recovery.sqlite3")
    owner = job(1)
    resume_task, restart_task, cancel_task = (task(owner, index) for index in range(1, 4))
    try:
        gateway.create_job(owner, [resume_task, restart_task, cancel_task])
        claims = [
            gateway.claim_next_task(now=NOW, worker_id=f"worker-{index}") for index in range(3)
        ]
        assert all(claim is not None for claim in claims)
        assert gateway.interrupt_abandoned(now=NOW + timedelta(seconds=1)) >= 3
        before = tuple(record.task.state for record in gateway.list_tasks(job_id=owner.id))
        gateway.interrupt_abandoned(now=NOW + timedelta(seconds=2))
        assert tuple(record.task.state for record in gateway.list_tasks(job_id=owner.id)) == before
        candidates = gateway.list_recovery_candidates()
        assert [candidate.task.task.id for candidate in candidates] == [
            resume_task.id,
            restart_task.id,
            cancel_task.id,
        ]
        assert all(
            candidate.attempts[-1].state is AttemptState.INTERRUPTED for candidate in candidates
        )
        resumed = gateway.set_recovery_decision(
            resume_task.id, action=RecoveryAction.RESUME, now=NOW
        )
        restarted = gateway.set_recovery_decision(
            restart_task.id, action=RecoveryAction.RESTART, now=NOW
        )
        cancelled = gateway.set_recovery_decision(
            cancel_task.id, action=RecoveryAction.CANCEL, now=NOW
        )
        assert resumed is not None and resumed.task.state is ArtifactTaskState.READY
        assert restarted is not None and restarted.task.state is ArtifactTaskState.READY
        assert cancelled is not None and cancelled.task.state is ArtifactTaskState.CANCELLED
        assert gateway.list_recovery_candidates() == ()
        assert not gateway.get_job(owner.id).recovery_required  # type: ignore[union-attr]
        assert (
            gateway.set_recovery_decision(cancel_task.id, action=RecoveryAction.CANCEL, now=NOW)
            is None
        )
    finally:
        gateway.close()


def test_invalid_persistent_transition_is_rejected_transactionally(tmp_path: Path) -> None:
    gateway = open_queue(tmp_path / "invalid.sqlite3")
    owner = job(1)
    item = task(owner, 1)
    try:
        gateway.create_job(owner, [item])
        with pytest.raises(PersistenceError):
            gateway.transition_task(
                item.id,
                expected=frozenset({ArtifactTaskState.PENDING}),
                target=ArtifactTaskState.COMPLETED,
                now=NOW,
            )
        assert gateway.get_task(item.id).task.state is ArtifactTaskState.PENDING  # type: ignore[union-attr]
    finally:
        gateway.close()


def test_upgrade_from_m5_preserves_legacy_job_and_creates_task(tmp_path: Path) -> None:
    database = tmp_path / "upgrade.sqlite3"
    config = Config()
    config.set_main_option("script_location", "src/noxflow/adapters/database/migrations")
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database}")
    command.upgrade(config, "0003_m5_media")
    gateway = SqliteDatabaseGateway(database)
    try:
        with gateway.engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO videos(id, external_id, title) "
                    "VALUES ('video-row', 'legacy-video', 'Vídeo legado')"
                )
            )
            connection.execute(
                text(
                    "INSERT INTO jobs(id, video_id, requested_artifact, media_strategy, status) "
                    "VALUES ('legacy-job', 'video-row', 'audio', 'adaptive', 'queued')"
                )
            )
    finally:
        gateway.close()
    command.upgrade(config, "head")
    upgraded = open_queue(database)
    try:
        record = upgraded.get_job(JobId("legacy-job"))
        assert record is not None and record.job.video_id == "legacy-video"
        tasks = upgraded.list_tasks(job_id=JobId("legacy-job"))
        assert len(tasks) == 1 and tasks[0].task.artifact_kind is ArtifactKind.AUDIO
    finally:
        upgraded.close()


def test_upgrade_from_m6_adds_technical_detail_and_preserves_existing_tasks(
    tmp_path: Path,
) -> None:
    database = tmp_path / "upgrade-technical-detail.sqlite3"
    config = Config()
    config.set_main_option("script_location", "src/noxflow/adapters/database/migrations")
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database}")
    command.upgrade(config, "0004_m6_queue")
    pre_upgrade = SqliteDatabaseGateway(database)
    try:
        owner = job(1)
        item = task(owner, 1)
        pre_upgrade.create_job(owner, [item])
    finally:
        pre_upgrade.close()

    command.upgrade(config, "head")
    upgraded = open_queue(database)
    try:
        inspector = inspect(upgraded.engine)
        columns = {column["name"] for column in inspector.get_columns("artifact_tasks")}
        assert "technical_detail" in columns

        preserved = upgraded.get_task(ArtifactTaskId(f"task-{owner.id.value}-1"))
        assert preserved is not None and preserved.technical_detail is None

        claim = upgraded.claim_next_task(now=NOW, worker_id="detail-worker")
        assert claim is not None
        updated = upgraded.finish_task_attempt(
            claim.task.task.id,
            execution_token=claim.attempt.execution_token,
            target=ArtifactTaskState.FAILED,
            attempt_state=AttemptState.FAILED,
            now=NOW,
            error_code="ytdlp_media_unavailable",
            error_message="O yt-dlp não conseguiu obter a mídia planejada.",
            technical_detail="ERROR: [youtube] abcdefghijk: format 137 unavailable",
            attempt_error_code="ytdlp_media_unavailable",
            attempt_error_message="O yt-dlp não conseguiu obter a mídia planejada.",
            attempt_technical_detail="ERROR: [youtube] abcdefghijk: format 137 unavailable",
        )
        assert (
            updated is not None
            and updated.technical_detail == "ERROR: [youtube] abcdefghijk: format 137 unavailable"
        )
    finally:
        upgraded.close()

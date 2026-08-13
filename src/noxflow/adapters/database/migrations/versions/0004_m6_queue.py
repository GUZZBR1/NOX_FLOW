"""Upgrade the foundation job placeholders to the persistent M6 queue."""

import sqlalchemy as sa
from alembic import op

revision = "0004_m6_queue"
down_revision = "0003_m5_media"
branch_labels = None
depends_on = None

_UTC_NOW = sa.text("(strftime('%Y-%m-%dT%H:%M:%SZ','now'))")


def upgrade() -> None:
    # SQLite batch table replacement can fire legacy FK actions while rebuilding jobs.
    # Preserve M1 attempt/artifact rows explicitly and restore them transactionally.
    op.execute("CREATE TEMP TABLE m6_legacy_attempts AS SELECT * FROM attempts")
    op.execute("CREATE TEMP TABLE m6_legacy_artifacts AS SELECT * FROM artifacts")
    with op.batch_alter_table("jobs") as batch:
        batch.drop_constraint("ck_jobs_status", type_="check")
        batch.drop_constraint("ck_jobs_artifact", type_="check")
        batch.drop_index("ix_jobs_status_created_at")
        batch.alter_column("requested_artifact", existing_type=sa.String(16), nullable=True)
        batch.add_column(sa.Column("queue_sequence", sa.Integer()))
        batch.add_column(sa.Column("video_external_id", sa.String(255)))
        batch.add_column(sa.Column("title", sa.Text()))
        batch.add_column(sa.Column("plan_version", sa.Integer(), server_default=sa.text("1")))
        batch.add_column(sa.Column("plan_json", sa.Text(), server_default=sa.text("'{}'")))
        batch.add_column(sa.Column("error_message", sa.Text()))
        batch.add_column(
            sa.Column(
                "recovery_required", sa.Boolean(), nullable=False, server_default=sa.text("0")
            )
        )
        batch.add_column(sa.Column("started_at", sa.String(32)))
        batch.add_column(sa.Column("completed_at", sa.String(32)))

    op.execute(
        "UPDATE jobs SET queue_sequence = (SELECT count(*) FROM jobs AS earlier "
        "WHERE earlier.created_at < jobs.created_at OR "
        "(earlier.created_at = jobs.created_at AND earlier.id <= jobs.id)), "
        "video_external_id = coalesce((SELECT external_id FROM videos "
        "WHERE videos.id = jobs.video_id), 'legacy:' || jobs.id), "
        "title = coalesce((SELECT title FROM videos WHERE videos.id = jobs.video_id), "
        "'Job legado'), plan_json = json_object('legacy_requested_artifact', requested_artifact, "
        "'legacy_media_strategy', media_strategy), "
        "status = CASE status WHEN 'succeeded' THEN 'completed' ELSE status END"
    )

    with op.batch_alter_table("jobs") as batch:
        batch.alter_column("queue_sequence", existing_type=sa.Integer(), nullable=False)
        batch.alter_column("video_external_id", existing_type=sa.String(255), nullable=False)
        batch.alter_column("title", existing_type=sa.Text(), nullable=False)
        batch.alter_column("plan_version", existing_type=sa.Integer(), nullable=False)
        batch.alter_column("plan_json", existing_type=sa.Text(), nullable=False)
        batch.create_unique_constraint("uq_jobs_queue_sequence", ["queue_sequence"])
        batch.create_check_constraint(
            "ck_jobs_status",
            "status IN ('queued','running','pausing','paused','completed','partial','failed',"
            "'cancelled','recovering')",
        )
        batch.create_check_constraint(
            "ck_jobs_artifact",
            "requested_artifact IS NULL OR "
            "requested_artifact IN ('video','audio','subtitle','thumbnail')",
        )
        batch.create_check_constraint("ck_jobs_queue_sequence", "queue_sequence > 0")
        batch.create_check_constraint("ck_jobs_plan_version", "plan_version > 0")
        batch.create_check_constraint("ck_jobs_plan_json", "json_valid(plan_json)")
        batch.create_index("ix_jobs_status_sequence", ["status", "queue_sequence"])

    op.execute(
        "UPDATE artifacts SET job_id = (SELECT job_id FROM m6_legacy_artifacts "
        "WHERE m6_legacy_artifacts.id = artifacts.id) "
        "WHERE id IN (SELECT id FROM m6_legacy_artifacts)"
    )
    op.execute(
        "INSERT OR IGNORE INTO artifacts(id, job_id, video_id, kind, relative_path, "
        "size_bytes, created_at) SELECT id, job_id, video_id, kind, relative_path, "
        "size_bytes, created_at FROM m6_legacy_artifacts"
    )

    op.create_table(
        "artifact_tasks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "job_id",
            sa.String(36),
            sa.ForeignKey("jobs.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("task_sequence", sa.Integer(), nullable=False),
        sa.Column("artifact_kind", sa.String(16), nullable=False),
        sa.Column("resource_class", sa.String(16), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("plan_version", sa.Integer(), nullable=False),
        sa.Column("plan_json", sa.Text(), nullable=False),
        sa.Column("artifact_identity", sa.String(128)),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default=sa.text("3")),
        sa.Column("attempts_started", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("retry_due_at", sa.String(32)),
        sa.Column("execution_token", sa.String(36)),
        sa.Column("worker_id", sa.String(128)),
        sa.Column("progress_bytes", sa.Integer()),
        sa.Column("progress_total_bytes", sa.Integer()),
        sa.Column("progress_speed_bps", sa.Float()),
        sa.Column("progress_eta_seconds", sa.Float()),
        sa.Column("error_code", sa.String(64)),
        sa.Column("error_message", sa.Text()),
        sa.Column("external_code", sa.String(64)),
        sa.Column("recovery_decision", sa.String(16)),
        sa.Column("relative_path", sa.Text()),
        sa.Column("staging_path", sa.Text()),
        sa.Column("started_at", sa.String(32)),
        sa.Column("completed_at", sa.String(32)),
        sa.Column("created_at", sa.String(32), nullable=False, server_default=_UTC_NOW),
        sa.Column("updated_at", sa.String(32), nullable=False, server_default=_UTC_NOW),
        sa.UniqueConstraint("job_id", "task_sequence", name="uq_artifact_tasks_job_sequence"),
        sa.CheckConstraint("task_sequence > 0", name="ck_artifact_tasks_sequence"),
        sa.CheckConstraint(
            "artifact_kind IN ('video','audio','transcript')", name="ck_artifact_tasks_kind"
        ),
        sa.CheckConstraint(
            "resource_class IN ('network','ffmpeg_light','ffmpeg_heavy','filesystem')",
            name="ck_artifact_tasks_resource",
        ),
        sa.CheckConstraint(
            "status IN ('pending','ready','running','retry_wait','paused','completed',"
            "'skipped_duplicate','failed','cancelled','interrupted')",
            name="ck_artifact_tasks_status",
        ),
        sa.CheckConstraint("plan_version > 0", name="ck_artifact_tasks_plan_version"),
        sa.CheckConstraint("json_valid(plan_json)", name="ck_artifact_tasks_plan_json"),
        sa.CheckConstraint("max_attempts > 0", name="ck_artifact_tasks_max_attempts"),
        sa.CheckConstraint(
            "attempts_started >= 0 AND attempts_started <= max_attempts",
            name="ck_artifact_tasks_attempts_started",
        ),
        sa.CheckConstraint(
            "progress_bytes IS NULL OR progress_bytes >= 0",
            name="ck_artifact_tasks_progress_bytes",
        ),
        sa.CheckConstraint(
            "progress_total_bytes IS NULL OR progress_total_bytes >= 0",
            name="ck_artifact_tasks_progress_total",
        ),
        sa.CheckConstraint(
            "progress_bytes IS NULL OR progress_total_bytes IS NULL OR "
            "progress_bytes <= progress_total_bytes",
            name="ck_artifact_tasks_progress_order",
        ),
        sa.CheckConstraint(
            "progress_speed_bps IS NULL OR progress_speed_bps >= 0",
            name="ck_artifact_tasks_progress_speed",
        ),
        sa.CheckConstraint(
            "progress_eta_seconds IS NULL OR progress_eta_seconds >= 0",
            name="ck_artifact_tasks_progress_eta",
        ),
        sa.CheckConstraint(
            "recovery_decision IS NULL OR "
            "recovery_decision IN ('resume','restart','cancel','completed','failed')",
            name="ck_artifact_tasks_recovery_decision",
        ),
        sa.CheckConstraint(
            "relative_path IS NULL OR length(trim(relative_path)) > 0",
            name="ck_artifact_tasks_relative_path",
        ),
        sa.CheckConstraint(
            "staging_path IS NULL OR length(trim(staging_path)) > 0",
            name="ck_artifact_tasks_staging_path",
        ),
    )
    op.create_index("ix_artifact_tasks_job_status", "artifact_tasks", ["job_id", "status"])
    op.create_index("ix_artifact_tasks_status_retry", "artifact_tasks", ["status", "retry_due_at"])
    op.create_index(
        "ix_artifact_tasks_identity_status", "artifact_tasks", ["artifact_identity", "status"]
    )
    op.create_index(
        "uq_artifact_tasks_running_identity",
        "artifact_tasks",
        ["artifact_identity"],
        unique=True,
        sqlite_where=sa.text("status = 'running' AND artifact_identity IS NOT NULL"),
    )

    op.execute(
        "INSERT INTO artifact_tasks(id, job_id, task_sequence, artifact_kind, resource_class, "
        "status, plan_version, plan_json, max_attempts, attempts_started, created_at, updated_at) "
        "SELECT lower(hex(randomblob(4))) || '-' || lower(hex(randomblob(2))) || '-4' || "
        "substr(lower(hex(randomblob(2))),2) || '-' || substr('89ab',abs(random()) % 4 + 1,1) || "
        "substr(lower(hex(randomblob(2))),2) || '-' || lower(hex(randomblob(6))), id, 1, "
        "CASE requested_artifact WHEN 'subtitle' THEN 'transcript' "
        "WHEN 'thumbnail' THEN 'video' ELSE requested_artifact END, "
        "CASE requested_artifact WHEN 'subtitle' THEN 'network' WHEN 'thumbnail' THEN 'network' "
        "ELSE 'ffmpeg_light' END, "
        "CASE status WHEN 'queued' THEN 'ready' WHEN 'running' THEN 'interrupted' "
        "WHEN 'completed' THEN 'completed' WHEN 'failed' THEN 'failed' "
        "WHEN 'cancelled' THEN 'cancelled' ELSE 'interrupted' END, "
        "plan_version, plan_json, 3, 0, created_at, updated_at FROM jobs"
    )

    with op.batch_alter_table("attempts") as batch:
        batch.drop_constraint("uq_attempts_job_number", type_="unique")
        batch.drop_constraint("ck_attempts_status", type_="check")
        batch.add_column(sa.Column("task_id", sa.String(36)))
        batch.add_column(sa.Column("error_message", sa.Text()))
        batch.add_column(sa.Column("external_code", sa.String(64)))
        batch.add_column(sa.Column("worker_id", sa.String(128)))
        batch.add_column(sa.Column("execution_token", sa.String(36)))
    op.execute(
        "INSERT OR IGNORE INTO attempts(id, job_id, attempt_number, status, started_at, "
        "completed_at, error_code) SELECT id, job_id, attempt_number, status, started_at, "
        "completed_at, error_code FROM m6_legacy_attempts"
    )
    op.execute(
        "UPDATE attempts SET task_id = (SELECT id FROM artifact_tasks "
        "WHERE artifact_tasks.job_id = attempts.job_id AND task_sequence = 1), "
        "execution_token = id"
    )
    op.execute(
        "UPDATE artifact_tasks SET attempts_started = coalesce((SELECT max(attempt_number) "
        "FROM attempts WHERE attempts.task_id = artifact_tasks.id), 0), "
        "max_attempts = max(3, coalesce((SELECT max(attempt_number) FROM attempts "
        "WHERE attempts.task_id = artifact_tasks.id), 0))"
    )
    with op.batch_alter_table("attempts") as batch:
        batch.alter_column("job_id", existing_type=sa.String(36), nullable=True)
        batch.alter_column("task_id", existing_type=sa.String(36), nullable=False)
        batch.alter_column("execution_token", existing_type=sa.String(36), nullable=False)
        batch.create_foreign_key(
            "fk_attempts_task_id_artifact_tasks",
            "artifact_tasks",
            ["task_id"],
            ["id"],
            ondelete="CASCADE",
        )
        batch.create_unique_constraint("uq_attempts_task_number", ["task_id", "attempt_number"])
        batch.create_check_constraint(
            "ck_attempts_status",
            "status IN ('running','succeeded','failed','cancelled','interrupted')",
        )
        batch.create_index("ix_attempts_task_id", ["task_id"])
    op.execute("DROP TABLE m6_legacy_attempts")
    op.execute("DROP TABLE m6_legacy_artifacts")

    op.execute(
        "UPDATE jobs SET status = 'recovering', recovery_required = 1 "
        "WHERE status IN ('running','pausing','recovering')"
    )
    op.execute(
        "UPDATE attempts SET status = 'interrupted', completed_at = "
        "strftime('%Y-%m-%dT%H:%M:%SZ','now'), error_code = 'interrupted' "
        "WHERE status = 'running' AND task_id IN "
        "(SELECT id FROM artifact_tasks WHERE status = 'interrupted')"
    )
    op.execute(
        "UPDATE schema_info SET schema_version = 4, "
        "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE schema_name = 'noxflow'"
    )


def downgrade() -> None:
    op.execute(
        "UPDATE attempts SET job_id = (SELECT job_id FROM artifact_tasks "
        "WHERE artifact_tasks.id = attempts.task_id) WHERE job_id IS NULL"
    )
    op.execute("UPDATE attempts SET status = 'failed' WHERE status = 'interrupted'")
    with op.batch_alter_table("attempts") as batch:
        batch.drop_index("ix_attempts_task_id")
        batch.drop_constraint("uq_attempts_task_number", type_="unique")
        batch.drop_constraint("ck_attempts_status", type_="check")
        batch.drop_constraint("fk_attempts_task_id_artifact_tasks", type_="foreignkey")
        batch.drop_column("execution_token")
        batch.drop_column("worker_id")
        batch.drop_column("external_code")
        batch.drop_column("error_message")
        batch.drop_column("task_id")
        batch.create_unique_constraint("uq_attempts_job_number", ["job_id", "attempt_number"])
        batch.create_check_constraint(
            "ck_attempts_status", "status IN ('running','succeeded','failed','cancelled')"
        )
        batch.alter_column("job_id", existing_type=sa.String(36), nullable=False)

    op.execute("CREATE TEMP TABLE m6_downgrade_attempts AS SELECT * FROM attempts")
    op.execute("CREATE TEMP TABLE m6_downgrade_artifacts AS SELECT * FROM artifacts")

    op.execute(
        "UPDATE jobs SET requested_artifact = coalesce(requested_artifact, "
        "(SELECT CASE artifact_kind WHEN 'transcript' THEN 'subtitle' ELSE artifact_kind END "
        "FROM artifact_tasks WHERE artifact_tasks.job_id = jobs.id "
        "ORDER BY task_sequence LIMIT 1), "
        "'video')"
    )
    op.drop_table("artifact_tasks")
    op.execute("PRAGMA ignore_check_constraints=ON")
    op.execute(
        "UPDATE jobs SET status = CASE status "
        "WHEN 'completed' THEN 'succeeded' WHEN 'partial' THEN 'failed' "
        "WHEN 'paused' THEN 'queued' WHEN 'pausing' THEN 'queued' "
        "WHEN 'recovering' THEN 'failed' ELSE status END"
    )
    with op.batch_alter_table("jobs") as batch:
        batch.drop_index("ix_jobs_status_sequence")
        batch.drop_constraint("uq_jobs_queue_sequence", type_="unique")
        batch.drop_constraint("ck_jobs_plan_json", type_="check")
        batch.drop_constraint("ck_jobs_plan_version", type_="check")
        batch.drop_constraint("ck_jobs_queue_sequence", type_="check")
        batch.drop_constraint("ck_jobs_artifact", type_="check")
        batch.drop_constraint("ck_jobs_status", type_="check")
        batch.drop_column("completed_at")
        batch.drop_column("started_at")
        batch.drop_column("recovery_required")
        batch.drop_column("error_message")
        batch.drop_column("plan_json")
        batch.drop_column("plan_version")
        batch.drop_column("title")
        batch.drop_column("video_external_id")
        batch.drop_column("queue_sequence")
        batch.alter_column("requested_artifact", existing_type=sa.String(16), nullable=False)
        batch.create_check_constraint(
            "ck_jobs_status", "status IN ('queued','running','succeeded','failed','cancelled')"
        )
        batch.create_check_constraint(
            "ck_jobs_artifact",
            "requested_artifact IN ('video','audio','subtitle','thumbnail')",
        )
        batch.create_index("ix_jobs_status_created_at", ["status", "created_at"])
    op.execute("PRAGMA ignore_check_constraints=OFF")

    op.execute(
        "INSERT OR IGNORE INTO attempts(id, job_id, attempt_number, status, started_at, "
        "completed_at, error_code) SELECT id, job_id, attempt_number, status, started_at, "
        "completed_at, error_code FROM m6_downgrade_attempts"
    )
    op.execute(
        "UPDATE artifacts SET job_id = (SELECT job_id FROM m6_downgrade_artifacts "
        "WHERE m6_downgrade_artifacts.id = artifacts.id) "
        "WHERE id IN (SELECT id FROM m6_downgrade_artifacts)"
    )
    op.execute(
        "INSERT OR IGNORE INTO artifacts(id, job_id, video_id, kind, relative_path, "
        "size_bytes, created_at) SELECT id, job_id, video_id, kind, relative_path, "
        "size_bytes, created_at FROM m6_downgrade_artifacts"
    )
    op.execute("DROP TABLE m6_downgrade_attempts")
    op.execute("DROP TABLE m6_downgrade_artifacts")

    op.execute(
        "UPDATE schema_info SET schema_version = 3, "
        "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE schema_name = 'noxflow'"
    )

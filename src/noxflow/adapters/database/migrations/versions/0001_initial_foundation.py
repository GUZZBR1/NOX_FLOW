"""Initial NoxFlow foundation schema."""

import sqlalchemy as sa
from alembic import op

revision = "0001_m1_foundation"
down_revision = None
branch_labels = None
depends_on = None

_created_updated = (
    sa.Column(
        "created_at",
        sa.String(32),
        server_default=sa.text("(strftime('%Y-%m-%dT%H:%M:%SZ','now'))"),
        nullable=False,
    ),
    sa.Column(
        "updated_at",
        sa.String(32),
        server_default=sa.text("(strftime('%Y-%m-%dT%H:%M:%SZ','now'))"),
        nullable=False,
    ),
)


def upgrade() -> None:
    op.create_table(
        "sources",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("external_id", sa.String(255), nullable=False),
        sa.Column("canonical_url", sa.Text(), nullable=False),
        sa.Column("title", sa.Text()),
        *_created_updated,
        sa.CheckConstraint("kind IN ('video','playlist','channel')", name="ck_sources_kind"),
        sa.CheckConstraint("length(trim(external_id)) > 0", name="ck_sources_external_id"),
        sa.CheckConstraint("length(trim(canonical_url)) > 0", name="ck_sources_canonical_url"),
        sa.UniqueConstraint("kind", "external_id", name="uq_sources_kind_external_id"),
    )
    op.create_table(
        "videos",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("external_id", sa.String(255), nullable=False, unique=True),
        sa.Column("title", sa.Text()),
        sa.Column("channel_external_id", sa.String(255)),
        sa.Column("duration_seconds", sa.Integer()),
        sa.Column("published_at", sa.String(32)),
        *_created_updated,
        sa.CheckConstraint(
            "duration_seconds IS NULL OR duration_seconds >= 0", name="ck_videos_duration"
        ),
        sa.CheckConstraint("length(trim(external_id)) > 0", name="ck_videos_external_id"),
    )
    op.create_table(
        "source_videos",
        sa.Column(
            "source_id",
            sa.String(36),
            sa.ForeignKey("sources.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "video_id",
            sa.String(36),
            sa.ForeignKey("videos.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("position", sa.Integer()),
        sa.CheckConstraint("position IS NULL OR position >= 0", name="ck_source_videos_position"),
    )
    op.create_index("ix_source_videos_video_id", "source_videos", ["video_id"])
    op.create_table(
        "subtitle_tracks",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "video_id",
            sa.String(36),
            sa.ForeignKey("videos.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("language", sa.String(64), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("display_name", sa.String(255)),
        sa.Column("is_original", sa.Boolean(), nullable=False, server_default=sa.false()),
        *_created_updated,
        sa.CheckConstraint("kind IN ('manual','automatic')", name="ck_subtitle_tracks_kind"),
        sa.CheckConstraint("length(trim(language)) > 0", name="ck_subtitle_tracks_language"),
        sa.UniqueConstraint(
            "video_id", "language", "kind", name="uq_subtitle_tracks_video_language_kind"
        ),
    )
    op.create_index("ix_subtitle_tracks_video_id", "subtitle_tracks", ["video_id"])
    op.create_table(
        "analysis_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "source_id",
            sa.String(36),
            sa.ForeignKey("sources.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column(
            "started_at",
            sa.String(32),
            server_default=sa.text("(strftime('%Y-%m-%dT%H:%M:%SZ','now'))"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.String(32)),
        sa.Column("error_code", sa.String(64)),
        sa.CheckConstraint(
            "status IN ('pending','running','succeeded','failed')", name="ck_analysis_runs_status"
        ),
    )
    op.create_index("ix_analysis_runs_source_status", "analysis_runs", ["source_id", "status"])
    op.create_table(
        "jobs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("video_id", sa.String(36), sa.ForeignKey("videos.id", ondelete="RESTRICT")),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("requested_artifact", sa.String(16), nullable=False),
        sa.Column("media_strategy", sa.String(16)),
        sa.Column("error_code", sa.String(64)),
        *_created_updated,
        sa.CheckConstraint(
            "status IN ('queued','running','succeeded','failed','cancelled')", name="ck_jobs_status"
        ),
        sa.CheckConstraint(
            "requested_artifact IN ('video','audio','subtitle','thumbnail')",
            name="ck_jobs_artifact",
        ),
        sa.CheckConstraint(
            "media_strategy IS NULL OR media_strategy IN ('progressive','adaptive')",
            name="ck_jobs_media_strategy",
        ),
    )
    op.create_index("ix_jobs_status_created_at", "jobs", ["status", "created_at"])
    op.create_index("ix_jobs_video_id", "jobs", ["video_id"])
    op.create_table(
        "artifacts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("job_id", sa.String(36), sa.ForeignKey("jobs.id", ondelete="SET NULL")),
        sa.Column("video_id", sa.String(36), sa.ForeignKey("videos.id", ondelete="SET NULL")),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("relative_path", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.Integer()),
        sa.Column(
            "created_at",
            sa.String(32),
            server_default=sa.text("(strftime('%Y-%m-%dT%H:%M:%SZ','now'))"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('video','audio','subtitle','thumbnail')", name="ck_artifacts_kind"
        ),
        sa.CheckConstraint("size_bytes IS NULL OR size_bytes >= 0", name="ck_artifacts_size"),
        sa.CheckConstraint("length(trim(relative_path)) > 0", name="ck_artifacts_path"),
    )
    op.create_index("ix_artifacts_job_id", "artifacts", ["job_id"])
    op.create_index("ix_artifacts_video_id", "artifacts", ["video_id"])
    op.create_table(
        "attempts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "job_id", sa.String(36), sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("attempt_number", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column(
            "started_at",
            sa.String(32),
            server_default=sa.text("(strftime('%Y-%m-%dT%H:%M:%SZ','now'))"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.String(32)),
        sa.Column("error_code", sa.String(64)),
        sa.CheckConstraint("attempt_number > 0", name="ck_attempts_number"),
        sa.CheckConstraint(
            "status IN ('running','succeeded','failed','cancelled')", name="ck_attempts_status"
        ),
        sa.UniqueConstraint("job_id", "attempt_number", name="uq_attempts_job_number"),
    )
    op.create_index("ix_attempts_job_id", "attempts", ["job_id"])
    op.create_table(
        "settings",
        sa.Column("key", sa.String(128), primary_key=True),
        sa.Column("value_json", sa.Text(), nullable=False),
        sa.Column(
            "updated_at",
            sa.String(32),
            server_default=sa.text("(strftime('%Y-%m-%dT%H:%M:%SZ','now'))"),
            nullable=False,
        ),
        sa.CheckConstraint("length(trim(key)) > 0", name="ck_settings_key"),
        sa.CheckConstraint("json_valid(value_json)", name="ck_settings_value_json"),
    )
    op.create_table(
        "schema_info",
        sa.Column("schema_name", sa.String(64), primary_key=True),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column(
            "installed_at",
            sa.String(32),
            server_default=sa.text("(strftime('%Y-%m-%dT%H:%M:%SZ','now'))"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.String(32),
            server_default=sa.text("(strftime('%Y-%m-%dT%H:%M:%SZ','now'))"),
            nullable=False,
        ),
        sa.CheckConstraint("schema_name = 'noxflow'", name="ck_schema_info_name"),
        sa.CheckConstraint("schema_version > 0", name="ck_schema_info_version"),
    )
    op.execute("INSERT INTO schema_info(schema_name, schema_version) VALUES ('noxflow', 1)")


def downgrade() -> None:
    for table in (
        "schema_info",
        "settings",
        "attempts",
        "artifacts",
        "jobs",
        "analysis_runs",
        "subtitle_tracks",
        "source_videos",
        "videos",
        "sources",
    ):
        op.drop_table(table)

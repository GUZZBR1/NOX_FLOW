"""Add the M4 transcript persistence contract without rewriting M3 data."""

import sqlalchemy as sa
from alembic import op

revision = "0002_m4_transcripts"
down_revision = "0001_m1_foundation"
branch_labels = None
depends_on = None

_UTC_NOW = sa.text("(strftime('%Y-%m-%dT%H:%M:%SZ','now'))")


def upgrade() -> None:
    op.add_column("subtitle_tracks", sa.Column("source_format", sa.String(32)))
    op.add_column("subtitle_tracks", sa.Column("source_reference", sa.Text()))
    op.add_column(
        "subtitle_tracks",
        sa.Column(
            "availability",
            sa.String(16),
            nullable=False,
            server_default=sa.text("'unknown'"),
        ),
    )
    with op.batch_alter_table("subtitle_tracks") as batch:
        batch.create_check_constraint(
            "ck_subtitle_tracks_availability",
            "availability IN ('unknown','available','unavailable')",
        )

    op.create_table(
        "transcript_artifacts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "video_id",
            sa.String(36),
            sa.ForeignKey("videos.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "artifact_type",
            sa.String(16),
            nullable=False,
            server_default=sa.text("'transcript'"),
        ),
        sa.Column("language", sa.String(64), nullable=False),
        sa.Column("track_type", sa.String(16), nullable=False),
        sa.Column("transcript_format", sa.String(16), nullable=False),
        sa.Column("schema_version", sa.String(32), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'planned'")),
        sa.Column("integrity", sa.String(16), nullable=False, server_default=sa.text("'unknown'")),
        sa.Column("relative_path", sa.Text()),
        sa.Column("size_bytes", sa.Integer()),
        sa.Column("error_code", sa.String(64)),
        sa.Column("created_at", sa.String(32), nullable=False, server_default=_UTC_NOW),
        sa.Column("updated_at", sa.String(32), nullable=False, server_default=_UTC_NOW),
        sa.CheckConstraint("artifact_type = 'transcript'", name="ck_transcript_artifacts_type"),
        sa.CheckConstraint(
            "track_type IN ('manual','automatic')", name="ck_transcript_artifacts_track_type"
        ),
        sa.CheckConstraint(
            "transcript_format IN ('txt','markdown','srt','vtt','json')",
            name="ck_transcript_artifacts_format",
        ),
        sa.CheckConstraint(
            "status IN "
            "('planned','preparing','processing','validating','completed','cancelled','failed','missing')",
            name="ck_transcript_artifacts_status",
        ),
        sa.CheckConstraint(
            "integrity IN ('unknown','valid','invalid','missing')",
            name="ck_transcript_artifacts_integrity",
        ),
        sa.CheckConstraint("length(trim(language)) > 0", name="ck_transcript_artifacts_language"),
        sa.CheckConstraint(
            "length(trim(schema_version)) > 0", name="ck_transcript_artifacts_schema_version"
        ),
        sa.CheckConstraint(
            "relative_path IS NULL OR length(trim(relative_path)) > 0",
            name="ck_transcript_artifacts_path",
        ),
        sa.CheckConstraint(
            "size_bytes IS NULL OR size_bytes >= 0", name="ck_transcript_artifacts_size"
        ),
        sa.CheckConstraint(
            "status != 'completed' OR "
            "(integrity = 'valid' AND relative_path IS NOT NULL AND size_bytes > 0)",
            name="ck_transcript_artifacts_completed",
        ),
        sa.UniqueConstraint(
            "video_id",
            "artifact_type",
            "language",
            "track_type",
            "transcript_format",
            "schema_version",
            name="uq_transcript_artifacts_identity",
        ),
    )
    op.create_index("ix_transcript_artifacts_video_id", "transcript_artifacts", ["video_id"])
    op.create_index("ix_transcript_artifacts_status", "transcript_artifacts", ["status"])
    op.execute(
        "UPDATE schema_info SET schema_version = 2, "
        "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE schema_name = 'noxflow'"
    )


def downgrade() -> None:
    op.drop_table("transcript_artifacts")
    with op.batch_alter_table("subtitle_tracks") as batch:
        batch.drop_constraint("ck_subtitle_tracks_availability", type_="check")
        batch.drop_column("availability")
        batch.drop_column("source_reference")
        batch.drop_column("source_format")
    op.execute(
        "UPDATE schema_info SET schema_version = 1, "
        "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE schema_name = 'noxflow'"
    )

"""Add integrity-backed M5 video and audio artifact persistence."""

import sqlalchemy as sa
from alembic import op

revision = "0003_m5_media"
down_revision = "0002_m4_transcripts"
branch_labels = None
depends_on = None

_UTC_NOW = sa.text("(strftime('%Y-%m-%dT%H:%M:%SZ','now'))")


def upgrade() -> None:
    op.create_table(
        "media_artifacts",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column(
            "video_id",
            sa.String(36),
            sa.ForeignKey("videos.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("artifact_type", sa.String(16), nullable=False),
        sa.Column("identity_key", sa.String(64), nullable=False),
        sa.Column("profile_key", sa.String(64), nullable=False),
        sa.Column("target_container", sa.String(16), nullable=False),
        sa.Column("target_height", sa.Integer()),
        sa.Column("target_fps", sa.Float()),
        sa.Column("video_codec", sa.String(64)),
        sa.Column("audio_codec", sa.String(64)),
        sa.Column("audio_bitrate_kbps", sa.Integer()),
        sa.Column("format_selector", sa.String(255)),
        sa.Column("schema_version", sa.String(32), nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default=sa.text("'planned'")),
        sa.Column("integrity", sa.String(16), nullable=False, server_default=sa.text("'unknown'")),
        sa.Column("relative_path", sa.Text()),
        sa.Column("size_bytes", sa.Integer()),
        sa.Column("error_code", sa.String(64)),
        sa.Column("created_at", sa.String(32), nullable=False, server_default=_UTC_NOW),
        sa.Column("updated_at", sa.String(32), nullable=False, server_default=_UTC_NOW),
        sa.CheckConstraint("artifact_type IN ('video','audio')", name="ck_media_artifacts_type"),
        sa.CheckConstraint(
            "status IN "
            "('planned','preparing','downloading','processing','validating','completed',"
            "'cancelled','failed','missing')",
            name="ck_media_artifacts_status",
        ),
        sa.CheckConstraint(
            "integrity IN ('unknown','valid','invalid','missing')",
            name="ck_media_artifacts_integrity",
        ),
        sa.CheckConstraint("length(identity_key) = 64", name="ck_media_artifacts_identity_key"),
        sa.CheckConstraint("length(trim(profile_key)) > 0", name="ck_media_artifacts_profile"),
        sa.CheckConstraint(
            "length(trim(target_container)) > 0", name="ck_media_artifacts_container"
        ),
        sa.CheckConstraint(
            "length(trim(schema_version)) > 0", name="ck_media_artifacts_schema_version"
        ),
        sa.CheckConstraint(
            "target_height IS NULL OR target_height > 0", name="ck_media_artifacts_height"
        ),
        sa.CheckConstraint("target_fps IS NULL OR target_fps > 0", name="ck_media_artifacts_fps"),
        sa.CheckConstraint(
            "audio_bitrate_kbps IS NULL OR audio_bitrate_kbps > 0",
            name="ck_media_artifacts_bitrate",
        ),
        sa.CheckConstraint(
            "(artifact_type = 'video' AND target_height IS NOT NULL) OR "
            "(artifact_type = 'audio' AND target_container = 'mp3' "
            "AND audio_bitrate_kbps IS NOT NULL AND target_height IS NULL)",
            name="ck_media_artifacts_kind_details",
        ),
        sa.CheckConstraint(
            "relative_path IS NULL OR length(trim(relative_path)) > 0",
            name="ck_media_artifacts_path",
        ),
        sa.CheckConstraint("size_bytes IS NULL OR size_bytes >= 0", name="ck_media_artifacts_size"),
        sa.CheckConstraint(
            "status != 'completed' OR "
            "(integrity = 'valid' AND relative_path IS NOT NULL AND size_bytes > 0)",
            name="ck_media_artifacts_completed",
        ),
        sa.UniqueConstraint(
            "video_id", "artifact_type", "identity_key", name="uq_media_artifacts_identity"
        ),
    )
    op.create_index("ix_media_artifacts_video_id", "media_artifacts", ["video_id"])
    op.create_index("ix_media_artifacts_status", "media_artifacts", ["status"])
    op.execute(
        "UPDATE schema_info SET schema_version = 3, "
        "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE schema_name = 'noxflow'"
    )


def downgrade() -> None:
    op.drop_table("media_artifacts")
    op.execute(
        "UPDATE schema_info SET schema_version = 2, "
        "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE schema_name = 'noxflow'"
    )

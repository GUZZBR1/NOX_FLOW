from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

_UTC_NOW = text("(strftime('%Y-%m-%dT%H:%M:%SZ','now'))")


class UtcDateTime(TypeDecorator[datetime]):
    """Store aware datetimes as canonical RFC 3339 UTC text in SQLite."""

    impl = String(32)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> str | None:
        del dialect
        if value is None:
            return None
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("datetime deve possuir timezone")
        return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")

    def process_result_value(self, value: str | None, dialect: Dialect) -> datetime | None:
        del dialect
        if value is None:
            return None
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("datetime persistido não possui timezone")
        return parsed.astimezone(UTC)


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime(), nullable=False, server_default=_UTC_NOW
    )
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime(), nullable=False, server_default=_UTC_NOW
    )


class SourceRow(TimestampMixin, Base):
    __tablename__ = "sources"
    __table_args__ = (
        UniqueConstraint("kind", "external_id", name="uq_sources_kind_external_id"),
        CheckConstraint("kind IN ('video','playlist','channel')", name="ck_sources_kind"),
        CheckConstraint("length(trim(external_id)) > 0", name="ck_sources_external_id"),
        CheckConstraint("length(trim(canonical_url)) > 0", name="ck_sources_canonical_url"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    canonical_url: Mapped[str] = mapped_column(Text, nullable=False)
    title: Mapped[str | None] = mapped_column(Text)


class VideoRow(TimestampMixin, Base):
    __tablename__ = "videos"
    __table_args__ = (
        CheckConstraint(
            "duration_seconds IS NULL OR duration_seconds >= 0", name="ck_videos_duration"
        ),
        CheckConstraint("length(trim(external_id)) > 0", name="ck_videos_external_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    external_id: Mapped[str] = mapped_column(String(255), nullable=False, unique=True)
    title: Mapped[str | None] = mapped_column(Text)
    channel_external_id: Mapped[str | None] = mapped_column(String(255))
    duration_seconds: Mapped[int | None] = mapped_column(Integer)
    published_at: Mapped[datetime | None] = mapped_column(UtcDateTime())


class SourceVideoRow(Base):
    __tablename__ = "source_videos"
    __table_args__ = (
        CheckConstraint("position IS NULL OR position >= 0", name="ck_source_videos_position"),
        Index("ix_source_videos_video_id", "video_id"),
    )

    source_id: Mapped[str] = mapped_column(
        ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True
    )
    video_id: Mapped[str] = mapped_column(
        ForeignKey("videos.id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int | None] = mapped_column(Integer)


class SubtitleTrackRow(TimestampMixin, Base):
    __tablename__ = "subtitle_tracks"
    __table_args__ = (
        UniqueConstraint(
            "video_id", "language", "kind", name="uq_subtitle_tracks_video_language_kind"
        ),
        CheckConstraint("kind IN ('manual','automatic')", name="ck_subtitle_tracks_kind"),
        CheckConstraint(
            "availability IN ('unknown','available','unavailable')",
            name="ck_subtitle_tracks_availability",
        ),
        CheckConstraint("length(trim(language)) > 0", name="ck_subtitle_tracks_language"),
        Index("ix_subtitle_tracks_video_id", "video_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    video_id: Mapped[str] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"))
    language: Mapped[str] = mapped_column(String(64), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    display_name: Mapped[str | None] = mapped_column(String(255))
    is_original: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("0")
    )
    source_format: Mapped[str | None] = mapped_column(String(32))
    source_reference: Mapped[str | None] = mapped_column(Text)
    availability: Mapped[str] = mapped_column(
        String(16), nullable=False, default="unknown", server_default=text("'unknown'")
    )


class AnalysisRunRow(Base):
    __tablename__ = "analysis_runs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','running','succeeded','failed')",
            name="ck_analysis_runs_status",
        ),
        Index("ix_analysis_runs_source_status", "source_id", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        UtcDateTime(), nullable=False, server_default=_UTC_NOW
    )
    completed_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    error_code: Mapped[str | None] = mapped_column(String(64))


class JobRow(TimestampMixin, Base):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN "
            "('queued','running','pausing','paused','completed','partial','failed',"
            "'cancelled','recovering')",
            name="ck_jobs_status",
        ),
        CheckConstraint(
            "media_strategy IS NULL OR media_strategy IN ('progressive','adaptive')",
            name="ck_jobs_media_strategy",
        ),
        CheckConstraint(
            "requested_artifact IS NULL OR "
            "requested_artifact IN ('video','audio','subtitle','thumbnail')",
            name="ck_jobs_artifact",
        ),
        CheckConstraint("queue_sequence > 0", name="ck_jobs_queue_sequence"),
        CheckConstraint("plan_version > 0", name="ck_jobs_plan_version"),
        CheckConstraint("json_valid(plan_json)", name="ck_jobs_plan_json"),
        Index("ix_jobs_status_sequence", "status", "queue_sequence"),
        Index("ix_jobs_video_id", "video_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    queue_sequence: Mapped[int] = mapped_column(Integer, nullable=False, unique=True)
    video_id: Mapped[str | None] = mapped_column(ForeignKey("videos.id", ondelete="RESTRICT"))
    video_external_id: Mapped[str] = mapped_column(String(255), nullable=False)
    title: Mapped[str] = mapped_column(Text, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    requested_artifact: Mapped[str | None] = mapped_column(String(16))
    media_strategy: Mapped[str | None] = mapped_column(String(16))
    plan_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )
    plan_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="{}", server_default=text("'{}'")
    )
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    recovery_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("0")
    )
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    completed_at: Mapped[datetime | None] = mapped_column(UtcDateTime())


class ArtifactTaskRow(TimestampMixin, Base):
    __tablename__ = "artifact_tasks"
    __table_args__ = (
        UniqueConstraint("job_id", "task_sequence", name="uq_artifact_tasks_job_sequence"),
        CheckConstraint("task_sequence > 0", name="ck_artifact_tasks_sequence"),
        CheckConstraint(
            "artifact_kind IN ('video','audio','transcript')",
            name="ck_artifact_tasks_kind",
        ),
        CheckConstraint(
            "resource_class IN ('network','ffmpeg_light','ffmpeg_heavy','filesystem')",
            name="ck_artifact_tasks_resource",
        ),
        CheckConstraint(
            "status IN "
            "('pending','ready','running','retry_wait','paused','completed',"
            "'skipped_duplicate','failed','cancelled','interrupted')",
            name="ck_artifact_tasks_status",
        ),
        CheckConstraint("plan_version > 0", name="ck_artifact_tasks_plan_version"),
        CheckConstraint("json_valid(plan_json)", name="ck_artifact_tasks_plan_json"),
        CheckConstraint("max_attempts > 0", name="ck_artifact_tasks_max_attempts"),
        CheckConstraint(
            "attempts_started >= 0 AND attempts_started <= max_attempts",
            name="ck_artifact_tasks_attempts_started",
        ),
        CheckConstraint(
            "progress_bytes IS NULL OR progress_bytes >= 0",
            name="ck_artifact_tasks_progress_bytes",
        ),
        CheckConstraint(
            "progress_total_bytes IS NULL OR progress_total_bytes >= 0",
            name="ck_artifact_tasks_progress_total",
        ),
        CheckConstraint(
            "progress_bytes IS NULL OR progress_total_bytes IS NULL OR "
            "progress_bytes <= progress_total_bytes",
            name="ck_artifact_tasks_progress_order",
        ),
        CheckConstraint(
            "progress_speed_bps IS NULL OR progress_speed_bps >= 0",
            name="ck_artifact_tasks_progress_speed",
        ),
        CheckConstraint(
            "progress_eta_seconds IS NULL OR progress_eta_seconds >= 0",
            name="ck_artifact_tasks_progress_eta",
        ),
        CheckConstraint(
            "recovery_decision IS NULL OR "
            "recovery_decision IN ('resume','restart','cancel','completed','failed')",
            name="ck_artifact_tasks_recovery_decision",
        ),
        CheckConstraint(
            "relative_path IS NULL OR length(trim(relative_path)) > 0",
            name="ck_artifact_tasks_relative_path",
        ),
        CheckConstraint(
            "staging_path IS NULL OR length(trim(staging_path)) > 0",
            name="ck_artifact_tasks_staging_path",
        ),
        Index("ix_artifact_tasks_job_status", "job_id", "status"),
        Index("ix_artifact_tasks_status_retry", "status", "retry_due_at"),
        Index("ix_artifact_tasks_identity_status", "artifact_identity", "status"),
        Index(
            "uq_artifact_tasks_running_identity",
            "artifact_identity",
            unique=True,
            sqlite_where=text("status = 'running' AND artifact_identity IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    job_id: Mapped[str] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    task_sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    artifact_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    resource_class: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    plan_version: Mapped[int] = mapped_column(Integer, nullable=False)
    plan_json: Mapped[str] = mapped_column(Text, nullable=False)
    artifact_identity: Mapped[str | None] = mapped_column(String(128))
    max_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=3, server_default=text("3")
    )
    attempts_started: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    retry_due_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    execution_token: Mapped[str | None] = mapped_column(String(36))
    worker_id: Mapped[str | None] = mapped_column(String(128))
    progress_bytes: Mapped[int | None] = mapped_column(Integer)
    progress_total_bytes: Mapped[int | None] = mapped_column(Integer)
    progress_speed_bps: Mapped[float | None] = mapped_column(Float)
    progress_eta_seconds: Mapped[float | None] = mapped_column(Float)
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    technical_detail: Mapped[str | None] = mapped_column(Text)
    external_code: Mapped[str | None] = mapped_column(String(64))
    recovery_decision: Mapped[str | None] = mapped_column(String(16))
    relative_path: Mapped[str | None] = mapped_column(Text)
    staging_path: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    completed_at: Mapped[datetime | None] = mapped_column(UtcDateTime())


class ArtifactRow(Base):
    __tablename__ = "artifacts"
    __table_args__ = (
        CheckConstraint(
            "kind IN ('video','audio','subtitle','thumbnail')", name="ck_artifacts_kind"
        ),
        CheckConstraint("size_bytes IS NULL OR size_bytes >= 0", name="ck_artifacts_size"),
        CheckConstraint("length(trim(relative_path)) > 0", name="ck_artifacts_path"),
        Index("ix_artifacts_job_id", "job_id"),
        Index("ix_artifacts_video_id", "video_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id", ondelete="SET NULL"))
    video_id: Mapped[str | None] = mapped_column(ForeignKey("videos.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    relative_path: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(
        UtcDateTime(), nullable=False, server_default=_UTC_NOW
    )


class TranscriptArtifactRow(TimestampMixin, Base):
    __tablename__ = "transcript_artifacts"
    __table_args__ = (
        UniqueConstraint(
            "video_id",
            "artifact_type",
            "language",
            "track_type",
            "transcript_format",
            "schema_version",
            name="uq_transcript_artifacts_identity",
        ),
        CheckConstraint("artifact_type = 'transcript'", name="ck_transcript_artifacts_type"),
        CheckConstraint(
            "track_type IN ('manual','automatic')", name="ck_transcript_artifacts_track_type"
        ),
        CheckConstraint(
            "transcript_format IN ('txt','markdown','srt','vtt','json')",
            name="ck_transcript_artifacts_format",
        ),
        CheckConstraint(
            "status IN "
            "('planned','preparing','processing','validating','completed','cancelled','failed','missing')",
            name="ck_transcript_artifacts_status",
        ),
        CheckConstraint(
            "integrity IN ('unknown','valid','invalid','missing')",
            name="ck_transcript_artifacts_integrity",
        ),
        CheckConstraint("length(trim(language)) > 0", name="ck_transcript_artifacts_language"),
        CheckConstraint(
            "length(trim(schema_version)) > 0", name="ck_transcript_artifacts_schema_version"
        ),
        CheckConstraint(
            "relative_path IS NULL OR length(trim(relative_path)) > 0",
            name="ck_transcript_artifacts_path",
        ),
        CheckConstraint(
            "size_bytes IS NULL OR size_bytes >= 0", name="ck_transcript_artifacts_size"
        ),
        CheckConstraint(
            "status != 'completed' OR "
            "(integrity = 'valid' AND relative_path IS NOT NULL AND size_bytes > 0)",
            name="ck_transcript_artifacts_completed",
        ),
        Index("ix_transcript_artifacts_video_id", "video_id"),
        Index("ix_transcript_artifacts_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    video_id: Mapped[str] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"))
    artifact_type: Mapped[str] = mapped_column(
        String(16), nullable=False, default="transcript", server_default=text("'transcript'")
    )
    language: Mapped[str] = mapped_column(String(64), nullable=False)
    track_type: Mapped[str] = mapped_column(String(16), nullable=False)
    transcript_format: Mapped[str] = mapped_column(String(16), nullable=False)
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="planned", server_default=text("'planned'")
    )
    integrity: Mapped[str] = mapped_column(
        String(16), nullable=False, default="unknown", server_default=text("'unknown'")
    )
    relative_path: Mapped[str | None] = mapped_column(Text)
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(64))


class MediaArtifactRow(TimestampMixin, Base):
    __tablename__ = "media_artifacts"
    __table_args__ = (
        UniqueConstraint(
            "video_id", "artifact_type", "identity_key", name="uq_media_artifacts_identity"
        ),
        CheckConstraint("artifact_type IN ('video','audio')", name="ck_media_artifacts_type"),
        CheckConstraint(
            "status IN "
            "('planned','preparing','downloading','processing','validating','completed',"
            "'cancelled','failed','missing')",
            name="ck_media_artifacts_status",
        ),
        CheckConstraint(
            "integrity IN ('unknown','valid','invalid','missing')",
            name="ck_media_artifacts_integrity",
        ),
        CheckConstraint("length(identity_key) = 64", name="ck_media_artifacts_identity_key"),
        CheckConstraint("length(trim(profile_key)) > 0", name="ck_media_artifacts_profile"),
        CheckConstraint("length(trim(target_container)) > 0", name="ck_media_artifacts_container"),
        CheckConstraint(
            "length(trim(schema_version)) > 0", name="ck_media_artifacts_schema_version"
        ),
        CheckConstraint(
            "target_height IS NULL OR target_height > 0", name="ck_media_artifacts_height"
        ),
        CheckConstraint("target_fps IS NULL OR target_fps > 0", name="ck_media_artifacts_fps"),
        CheckConstraint(
            "audio_bitrate_kbps IS NULL OR audio_bitrate_kbps > 0",
            name="ck_media_artifacts_bitrate",
        ),
        CheckConstraint(
            "(artifact_type = 'video' AND target_height IS NOT NULL) OR "
            "(artifact_type = 'audio' AND target_container = 'mp3' "
            "AND audio_bitrate_kbps IS NOT NULL AND target_height IS NULL)",
            name="ck_media_artifacts_kind_details",
        ),
        CheckConstraint(
            "relative_path IS NULL OR length(trim(relative_path)) > 0",
            name="ck_media_artifacts_path",
        ),
        CheckConstraint("size_bytes IS NULL OR size_bytes >= 0", name="ck_media_artifacts_size"),
        CheckConstraint(
            "status != 'completed' OR "
            "(integrity = 'valid' AND relative_path IS NOT NULL AND size_bytes > 0)",
            name="ck_media_artifacts_completed",
        ),
        Index("ix_media_artifacts_video_id", "video_id"),
        Index("ix_media_artifacts_status", "status"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    video_id: Mapped[str] = mapped_column(ForeignKey("videos.id", ondelete="CASCADE"))
    artifact_type: Mapped[str] = mapped_column(String(16), nullable=False)
    identity_key: Mapped[str] = mapped_column(String(64), nullable=False)
    profile_key: Mapped[str] = mapped_column(String(64), nullable=False)
    target_container: Mapped[str] = mapped_column(String(16), nullable=False)
    target_height: Mapped[int | None] = mapped_column(Integer)
    target_fps: Mapped[float | None] = mapped_column(Float)
    video_codec: Mapped[str | None] = mapped_column(String(64))
    audio_codec: Mapped[str | None] = mapped_column(String(64))
    audio_bitrate_kbps: Mapped[int | None] = mapped_column(Integer)
    format_selector: Mapped[str | None] = mapped_column(String(255))
    schema_version: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="planned", server_default=text("'planned'")
    )
    integrity: Mapped[str] = mapped_column(
        String(16), nullable=False, default="unknown", server_default=text("'unknown'")
    )
    relative_path: Mapped[str | None] = mapped_column(Text)
    size_bytes: Mapped[int | None] = mapped_column(Integer)
    error_code: Mapped[str | None] = mapped_column(String(64))


class AttemptRow(Base):
    __tablename__ = "attempts"
    __table_args__ = (
        UniqueConstraint("task_id", "attempt_number", name="uq_attempts_task_number"),
        CheckConstraint("attempt_number > 0", name="ck_attempts_number"),
        CheckConstraint(
            "status IN ('running','succeeded','failed','cancelled','interrupted')",
            name="ck_attempts_status",
        ),
        Index("ix_attempts_job_id", "job_id"),
        Index("ix_attempts_task_id", "task_id"),
    )

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    job_id: Mapped[str | None] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"))
    task_id: Mapped[str] = mapped_column(
        ForeignKey("artifact_tasks.id", ondelete="CASCADE"), nullable=False
    )
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        UtcDateTime(), nullable=False, server_default=_UTC_NOW
    )
    completed_at: Mapped[datetime | None] = mapped_column(UtcDateTime())
    error_code: Mapped[str | None] = mapped_column(String(64))
    error_message: Mapped[str | None] = mapped_column(Text)
    external_code: Mapped[str | None] = mapped_column(String(64))
    worker_id: Mapped[str | None] = mapped_column(String(128))
    execution_token: Mapped[str] = mapped_column(String(36), nullable=False)


class SettingRow(Base):
    __tablename__ = "settings"
    __table_args__ = (
        CheckConstraint("length(trim(key)) > 0", name="ck_settings_key"),
        CheckConstraint("json_valid(value_json)", name="ck_settings_value_json"),
    )

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value_json: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime(), nullable=False, server_default=_UTC_NOW
    )


class SchemaInfoRow(Base):
    __tablename__ = "schema_info"
    __table_args__ = (
        CheckConstraint("schema_name = 'noxflow'", name="ck_schema_info_name"),
        CheckConstraint("schema_version > 0", name="ck_schema_info_version"),
    )

    schema_name: Mapped[str] = mapped_column(String(64), primary_key=True)
    schema_version: Mapped[int] = mapped_column(Integer, nullable=False)
    installed_at: Mapped[datetime] = mapped_column(
        UtcDateTime(), nullable=False, server_default=_UTC_NOW
    )
    updated_at: Mapped[datetime] = mapped_column(
        UtcDateTime(), nullable=False, server_default=_UTC_NOW
    )

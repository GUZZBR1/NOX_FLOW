from __future__ import annotations

import json
import os
import time
from collections.abc import Iterator, Sequence
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from datetime import datetime
from importlib import import_module
from importlib.resources import as_file, files
from pathlib import Path
from threading import Lock
from types import TracebackType
from typing import BinaryIO, Protocol, cast
from uuid import uuid4

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.util.exc import CommandError
from sqlalchemy import (
    Engine,
    case,
    create_engine,
    event,
    exists,
    func,
    inspect,
    or_,
    select,
    text,
    true,
    update,
)
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Connection, RowMapping
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.sql.base import Executable
from sqlalchemy.sql.elements import ColumnElement

from noxflow.adapters.database.models import (
    ArtifactTaskRow,
    AttemptRow,
    JobRow,
    MediaArtifactRow,
    SubtitleTrackRow,
    TranscriptArtifactRow,
    VideoRow,
)
from noxflow.domain.diagnostics import DatabaseDiagnostic
from noxflow.domain.errors import PersistenceError
from noxflow.domain.queue import (
    ArtifactKind,
    ArtifactTask,
    ArtifactTaskId,
    ArtifactTaskState,
    Job,
    JobId,
    JobState,
    PlanSnapshot,
    QueueProgress,
    RecoveryAction,
    ResourceClass,
    TaskProgress,
    aggregate_job_state,
    valid_job_transitions,
    valid_task_transitions,
)
from noxflow.ports.history import HistoryFilter, HistoryPage, HistoryRecord
from noxflow.ports.media_storage import MediaArtifactKey, MediaArtifactRecord, MediaArtifactType
from noxflow.ports.queue import (
    ArtifactTaskRecord,
    AttemptState,
    ClaimedTask,
    QueueJobRecord,
    QueueTaskSummary,
    RecoveryCandidate,
    TaskAttemptRecord,
)
from noxflow.ports.transcript_registry import (
    DiscoveredSubtitleTrack as DiscoveredSubtitleTrack,
)
from noxflow.ports.transcript_registry import (
    TranscriptArtifactKey as TranscriptArtifactKey,
)

_MIGRATION_LOCK = Lock()
EXPECTED_REVISION = "0005_queue_technical_detail"
EXPECTED_SCHEMA_VERSION = 5
EXPECTED_COLUMNS = {
    "sources": {"id", "kind", "external_id", "canonical_url", "title", "created_at", "updated_at"},
    "videos": {
        "id",
        "external_id",
        "title",
        "channel_external_id",
        "duration_seconds",
        "published_at",
        "created_at",
        "updated_at",
    },
    "source_videos": {"source_id", "video_id", "position"},
    "subtitle_tracks": {
        "id",
        "video_id",
        "language",
        "kind",
        "display_name",
        "is_original",
        "source_format",
        "source_reference",
        "availability",
        "created_at",
        "updated_at",
    },
    "analysis_runs": {
        "id",
        "source_id",
        "status",
        "started_at",
        "completed_at",
        "error_code",
    },
    "jobs": {
        "id",
        "queue_sequence",
        "video_id",
        "video_external_id",
        "title",
        "status",
        "requested_artifact",
        "media_strategy",
        "plan_version",
        "plan_json",
        "error_code",
        "error_message",
        "recovery_required",
        "started_at",
        "completed_at",
        "created_at",
        "updated_at",
    },
    "artifact_tasks": {
        "id",
        "job_id",
        "task_sequence",
        "artifact_kind",
        "resource_class",
        "status",
        "plan_version",
        "plan_json",
        "artifact_identity",
        "max_attempts",
        "attempts_started",
        "retry_due_at",
        "execution_token",
        "worker_id",
        "progress_bytes",
        "progress_total_bytes",
        "progress_speed_bps",
        "progress_eta_seconds",
        "error_code",
        "error_message",
        "technical_detail",
        "external_code",
        "recovery_decision",
        "relative_path",
        "staging_path",
        "started_at",
        "completed_at",
        "created_at",
        "updated_at",
    },
    "artifacts": {
        "id",
        "job_id",
        "video_id",
        "kind",
        "relative_path",
        "size_bytes",
        "created_at",
    },
    "transcript_artifacts": {
        "id",
        "video_id",
        "artifact_type",
        "language",
        "track_type",
        "transcript_format",
        "schema_version",
        "status",
        "integrity",
        "relative_path",
        "size_bytes",
        "error_code",
        "created_at",
        "updated_at",
    },
    "media_artifacts": {
        "id",
        "video_id",
        "artifact_type",
        "identity_key",
        "profile_key",
        "target_container",
        "target_height",
        "target_fps",
        "video_codec",
        "audio_codec",
        "audio_bitrate_kbps",
        "format_selector",
        "schema_version",
        "status",
        "integrity",
        "relative_path",
        "size_bytes",
        "error_code",
        "created_at",
        "updated_at",
    },
    "attempts": {
        "id",
        "job_id",
        "task_id",
        "attempt_number",
        "status",
        "started_at",
        "completed_at",
        "error_code",
        "error_message",
        "external_code",
        "worker_id",
        "execution_token",
    },
    "settings": {"key", "value_json", "updated_at"},
    "schema_info": {"schema_name", "schema_version", "installed_at", "updated_at"},
    "alembic_version": {"version_num"},
}


@dataclass(frozen=True, slots=True)
class VideoRecord:
    id: str
    external_id: str
    title: str | None
    channel_external_id: str | None
    duration_seconds: int | None
    published_at: datetime | None


@dataclass(frozen=True, slots=True)
class SubtitleTrackRecord:
    id: str
    video_id: str
    language: str
    track_type: str
    display_name: str | None
    is_original: bool
    source_format: str | None
    source_reference: str | None
    availability: str


@dataclass(frozen=True, slots=True)
class TranscriptArtifactRecord:
    id: str
    key: TranscriptArtifactKey
    status: str
    integrity: str
    relative_path: str | None
    size_bytes: int | None
    error_code: str | None
    created_at: datetime
    updated_at: datetime


class _MsvcrtModule(Protocol):
    LK_NBLCK: int
    LK_UNLCK: int

    def locking(self, file_descriptor: int, mode: int, number_of_bytes: int) -> None: ...


class _FcntlModule(Protocol):
    LOCK_EX: int
    LOCK_NB: int
    LOCK_UN: int

    def flock(self, file_descriptor: int, operation: int) -> None: ...


class _MigrationFileLock(AbstractContextManager[None]):
    def __init__(self, path: Path, timeout_seconds: float = 15.0) -> None:
        self._path = path
        self._timeout = timeout_seconds
        self._stream: BinaryIO | None = None

    def __enter__(self) -> None:
        stream = self._path.open("a+b")
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        deadline = time.monotonic() + self._timeout
        while True:
            try:
                self._acquire(stream)
                self._stream = stream
                return None
            except OSError as error:
                if time.monotonic() >= deadline:
                    stream.close()
                    raise PersistenceError(
                        "Outra instância está atualizando o banco de dados."
                    ) from error
                time.sleep(0.05)

    def __exit__(
        self,
        error_type: type[BaseException] | None,
        error: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        del error_type, error, traceback
        stream = self._stream
        if stream is None:
            return
        try:
            self._release(stream)
        finally:
            stream.close()
            self._stream = None

    @staticmethod
    def _acquire(stream: BinaryIO) -> None:
        if os.name == "nt":
            msvcrt = cast(_MsvcrtModule, import_module("msvcrt"))
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            fcntl = cast(_FcntlModule, import_module("fcntl"))
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    @staticmethod
    def _release(stream: BinaryIO) -> None:
        if os.name == "nt":
            msvcrt = cast(_MsvcrtModule, import_module("msvcrt"))
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            fcntl = cast(_FcntlModule, import_module("fcntl"))
            fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


class _Cursor(Protocol):
    def execute(self, statement: str) -> object: ...

    def close(self) -> None: ...


class _DbapiConnection(Protocol):
    def cursor(self) -> _Cursor: ...


def _enable_sqlite_foreign_keys(connection: _DbapiConnection, record: object) -> None:
    del record
    cursor = connection.cursor()
    cursor.execute("PRAGMA foreign_keys=ON")
    cursor.execute("PRAGMA busy_timeout=5000")
    cursor.close()


class TranscriptDatabaseTransaction:
    """Typed transcript persistence operations sharing one SQLite transaction."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def upsert_video(
        self,
        *,
        external_id: str,
        title: str | None = None,
        channel_external_id: str | None = None,
        duration_seconds: int | None = None,
        published_at: datetime | None = None,
    ) -> VideoRecord:
        statement = sqlite_insert(VideoRow).values(
            id=str(uuid4()),
            external_id=external_id,
            title=title,
            channel_external_id=channel_external_id,
            duration_seconds=duration_seconds,
            published_at=published_at,
        )
        statement = statement.on_conflict_do_update(
            index_elements=[VideoRow.external_id],
            set_={
                "title": func.coalesce(statement.excluded.title, VideoRow.title),
                "channel_external_id": func.coalesce(
                    statement.excluded.channel_external_id,
                    VideoRow.channel_external_id,
                ),
                "duration_seconds": func.coalesce(
                    statement.excluded.duration_seconds,
                    VideoRow.duration_seconds,
                ),
                "published_at": func.coalesce(
                    statement.excluded.published_at,
                    VideoRow.published_at,
                ),
                "updated_at": text("strftime('%Y-%m-%dT%H:%M:%SZ','now')"),
            },
        )
        self._connection.execute(statement)
        row = (
            self._connection.execute(
                select(
                    VideoRow.id,
                    VideoRow.external_id,
                    VideoRow.title,
                    VideoRow.channel_external_id,
                    VideoRow.duration_seconds,
                    VideoRow.published_at,
                ).where(VideoRow.external_id == external_id)
            )
            .mappings()
            .one()
        )
        return _video_record(row)

    def upsert_subtitle_tracks(
        self,
        *,
        video_external_id: str,
        tracks: Sequence[DiscoveredSubtitleTrack],
        mark_others_unavailable: bool = True,
    ) -> tuple[SubtitleTrackRecord, ...]:
        video_id = self._video_id(video_external_id)
        if mark_others_unavailable:
            self._connection.execute(
                update(SubtitleTrackRow)
                .where(SubtitleTrackRow.video_id == video_id)
                .values(
                    availability="unavailable",
                    updated_at=text("strftime('%Y-%m-%dT%H:%M:%SZ','now')"),
                )
            )
        identities: list[tuple[str, str]] = []
        for track in tracks:
            identities.append((track.language, track.track_type))
            statement = sqlite_insert(SubtitleTrackRow).values(
                id=str(uuid4()),
                video_id=video_id,
                language=track.language,
                kind=track.track_type,
                display_name=track.display_name,
                is_original=track.is_original,
                source_format=track.source_format,
                source_reference=track.source_reference,
                availability=track.availability,
            )
            statement = statement.on_conflict_do_update(
                index_elements=[
                    SubtitleTrackRow.video_id,
                    SubtitleTrackRow.language,
                    SubtitleTrackRow.kind,
                ],
                set_={
                    "display_name": statement.excluded.display_name,
                    "is_original": statement.excluded.is_original,
                    "source_format": statement.excluded.source_format,
                    "source_reference": statement.excluded.source_reference,
                    "availability": statement.excluded.availability,
                    "updated_at": text("strftime('%Y-%m-%dT%H:%M:%SZ','now')"),
                },
            )
            self._connection.execute(statement)

        if not identities:
            return ()
        rows = self._connection.execute(
            select(
                SubtitleTrackRow.id,
                SubtitleTrackRow.video_id,
                SubtitleTrackRow.language,
                SubtitleTrackRow.kind,
                SubtitleTrackRow.display_name,
                SubtitleTrackRow.is_original,
                SubtitleTrackRow.source_format,
                SubtitleTrackRow.source_reference,
                SubtitleTrackRow.availability,
            ).where(
                SubtitleTrackRow.video_id == video_id,
                SubtitleTrackRow.availability != "unavailable",
            )
        ).mappings()
        return tuple(_subtitle_track_record(row) for row in rows)

    def find_transcript_artifact(
        self, key: TranscriptArtifactKey
    ) -> TranscriptArtifactRecord | None:
        row = self._connection.execute(self._artifact_select(key)).mappings().one_or_none()
        return None if row is None else _transcript_artifact_record(row)

    def register_transcript_artifact(
        self,
        key: TranscriptArtifactKey,
        *,
        relative_path: str,
        size_bytes: int,
    ) -> TranscriptArtifactRecord:
        return self._upsert_artifact(
            key,
            status="completed",
            integrity="valid",
            relative_path=relative_path,
            size_bytes=size_bytes,
            error_code=None,
        )

    def update_transcript_artifact_state(
        self,
        key: TranscriptArtifactKey,
        *,
        status: str,
        integrity: str = "unknown",
        relative_path: str | None = None,
        size_bytes: int | None = None,
        error_code: str | None = None,
    ) -> TranscriptArtifactRecord:
        return self._upsert_artifact(
            key,
            status=status,
            integrity=integrity,
            relative_path=relative_path,
            size_bytes=size_bytes,
            error_code=error_code,
        )

    def mark_transcript_artifact_missing(
        self, key: TranscriptArtifactKey
    ) -> TranscriptArtifactRecord | None:
        existing = self.find_transcript_artifact(key)
        if existing is None:
            return None
        return self._upsert_artifact(
            key,
            status="missing",
            integrity="missing",
            relative_path=existing.relative_path,
            size_bytes=existing.size_bytes,
            error_code="ARTIFACT_MISSING",
        )

    def mark_transcript_artifact_invalid(
        self, key: TranscriptArtifactKey
    ) -> TranscriptArtifactRecord | None:
        existing = self.find_transcript_artifact(key)
        if existing is None:
            return None
        return self._upsert_artifact(
            key,
            status="failed",
            integrity="invalid",
            relative_path=existing.relative_path,
            size_bytes=existing.size_bytes,
            error_code="ARTIFACT_INVALID",
        )

    def find_media_artifact(self, key: MediaArtifactKey) -> MediaArtifactRecord | None:
        row = self._connection.execute(self._media_artifact_select(key)).mappings().one_or_none()
        return None if row is None else _media_artifact_record(row)

    def register_media_artifact(
        self,
        key: MediaArtifactKey,
        *,
        relative_path: str,
        size_bytes: int,
    ) -> MediaArtifactRecord:
        return self._upsert_media_artifact(
            key,
            status="completed",
            integrity="valid",
            relative_path=relative_path,
            size_bytes=size_bytes,
            error_code=None,
        )

    def update_media_artifact_state(
        self,
        key: MediaArtifactKey,
        *,
        status: str,
        integrity: str = "unknown",
        relative_path: str | None = None,
        size_bytes: int | None = None,
        error_code: str | None = None,
    ) -> MediaArtifactRecord:
        return self._upsert_media_artifact(
            key,
            status=status,
            integrity=integrity,
            relative_path=relative_path,
            size_bytes=size_bytes,
            error_code=error_code,
        )

    def mark_media_artifact_missing(self, key: MediaArtifactKey) -> MediaArtifactRecord | None:
        existing = self.find_media_artifact(key)
        if existing is None:
            return None
        return self._upsert_media_artifact(
            key,
            status="missing",
            integrity="missing",
            relative_path=existing.relative_path,
            size_bytes=existing.size_bytes,
            error_code="ARTIFACT_MISSING",
        )

    def mark_media_artifact_invalid(self, key: MediaArtifactKey) -> MediaArtifactRecord | None:
        existing = self.find_media_artifact(key)
        if existing is None:
            return None
        return self._upsert_media_artifact(
            key,
            status="failed",
            integrity="invalid",
            relative_path=existing.relative_path,
            size_bytes=existing.size_bytes,
            error_code="ARTIFACT_INVALID",
        )

    def _upsert_media_artifact(
        self,
        key: MediaArtifactKey,
        *,
        status: str,
        integrity: str,
        relative_path: str | None,
        size_bytes: int | None,
        error_code: str | None,
    ) -> MediaArtifactRecord:
        video_id = self._video_id(key.video_external_id)
        statement = sqlite_insert(MediaArtifactRow).values(
            id=str(uuid4()),
            video_id=video_id,
            artifact_type=key.artifact_type.value,
            identity_key=key.identity_key,
            profile_key=key.profile_key,
            target_container=key.target_container,
            target_height=key.target_height,
            target_fps=key.target_fps,
            video_codec=key.video_codec,
            audio_codec=key.audio_codec,
            audio_bitrate_kbps=key.audio_bitrate_kbps,
            format_selector=key.format_selector,
            schema_version=key.schema_version,
            status=status,
            integrity=integrity,
            relative_path=relative_path,
            size_bytes=size_bytes,
            error_code=error_code,
        )
        statement = statement.on_conflict_do_update(
            index_elements=[
                MediaArtifactRow.video_id,
                MediaArtifactRow.artifact_type,
                MediaArtifactRow.identity_key,
            ],
            set_={
                "status": statement.excluded.status,
                "integrity": statement.excluded.integrity,
                "relative_path": statement.excluded.relative_path,
                "size_bytes": statement.excluded.size_bytes,
                "error_code": statement.excluded.error_code,
                "updated_at": text("strftime('%Y-%m-%dT%H:%M:%SZ','now')"),
            },
        )
        self._connection.execute(statement)
        result = self.find_media_artifact(key)
        if result is None:  # pragma: no cover - guarded by the preceding insert
            raise PersistenceError("O artefato de mídia não pôde ser registrado.")
        return result

    def _media_artifact_select(self, key: MediaArtifactKey) -> Executable:
        return (
            select(
                MediaArtifactRow.id,
                VideoRow.external_id.label("video_external_id"),
                MediaArtifactRow.artifact_type,
                MediaArtifactRow.profile_key,
                MediaArtifactRow.target_container,
                MediaArtifactRow.target_height,
                MediaArtifactRow.target_fps,
                MediaArtifactRow.video_codec,
                MediaArtifactRow.audio_codec,
                MediaArtifactRow.audio_bitrate_kbps,
                MediaArtifactRow.format_selector,
                MediaArtifactRow.schema_version,
                MediaArtifactRow.status,
                MediaArtifactRow.integrity,
                MediaArtifactRow.relative_path,
                MediaArtifactRow.size_bytes,
                MediaArtifactRow.error_code,
                MediaArtifactRow.created_at,
                MediaArtifactRow.updated_at,
            )
            .join(VideoRow, VideoRow.id == MediaArtifactRow.video_id)
            .where(
                VideoRow.external_id == key.video_external_id,
                MediaArtifactRow.artifact_type == key.artifact_type.value,
                MediaArtifactRow.identity_key == key.identity_key,
            )
        )

    def _upsert_artifact(
        self,
        key: TranscriptArtifactKey,
        *,
        status: str,
        integrity: str,
        relative_path: str | None,
        size_bytes: int | None,
        error_code: str | None,
    ) -> TranscriptArtifactRecord:
        video_id = self._video_id(key.video_external_id)
        statement = sqlite_insert(TranscriptArtifactRow).values(
            id=str(uuid4()),
            video_id=video_id,
            artifact_type=key.artifact_type,
            language=key.language,
            track_type=key.track_type,
            transcript_format=key.transcript_format,
            schema_version=key.schema_version,
            status=status,
            integrity=integrity,
            relative_path=relative_path,
            size_bytes=size_bytes,
            error_code=error_code,
        )
        statement = statement.on_conflict_do_update(
            index_elements=[
                TranscriptArtifactRow.video_id,
                TranscriptArtifactRow.artifact_type,
                TranscriptArtifactRow.language,
                TranscriptArtifactRow.track_type,
                TranscriptArtifactRow.transcript_format,
                TranscriptArtifactRow.schema_version,
            ],
            set_={
                "status": statement.excluded.status,
                "integrity": statement.excluded.integrity,
                "relative_path": statement.excluded.relative_path,
                "size_bytes": statement.excluded.size_bytes,
                "error_code": statement.excluded.error_code,
                "updated_at": text("strftime('%Y-%m-%dT%H:%M:%SZ','now')"),
            },
        )
        self._connection.execute(statement)
        result = self.find_transcript_artifact(key)
        if result is None:  # pragma: no cover - guarded by the preceding insert
            raise PersistenceError("O artefato de transcrição não pôde ser registrado.")
        return result

    def _artifact_select(self, key: TranscriptArtifactKey) -> Executable:
        return (
            select(
                TranscriptArtifactRow.id,
                VideoRow.external_id.label("video_external_id"),
                TranscriptArtifactRow.artifact_type,
                TranscriptArtifactRow.language,
                TranscriptArtifactRow.track_type,
                TranscriptArtifactRow.transcript_format,
                TranscriptArtifactRow.schema_version,
                TranscriptArtifactRow.status,
                TranscriptArtifactRow.integrity,
                TranscriptArtifactRow.relative_path,
                TranscriptArtifactRow.size_bytes,
                TranscriptArtifactRow.error_code,
                TranscriptArtifactRow.created_at,
                TranscriptArtifactRow.updated_at,
            )
            .join(VideoRow, VideoRow.id == TranscriptArtifactRow.video_id)
            .where(
                VideoRow.external_id == key.video_external_id,
                TranscriptArtifactRow.artifact_type == key.artifact_type,
                TranscriptArtifactRow.language == key.language,
                TranscriptArtifactRow.track_type == key.track_type,
                TranscriptArtifactRow.transcript_format == key.transcript_format,
                TranscriptArtifactRow.schema_version == key.schema_version,
            )
        )

    def _video_id(self, external_id: str) -> str:
        video_id = self._connection.execute(
            select(VideoRow.id).where(VideoRow.external_id == external_id)
        ).scalar_one_or_none()
        if video_id is None:
            raise PersistenceError("O vídeo precisa ser persistido antes de suas transcrições.")
        return video_id


def _video_record(row: RowMapping) -> VideoRecord:
    return VideoRecord(
        id=cast(str, row["id"]),
        external_id=cast(str, row["external_id"]),
        title=cast(str | None, row["title"]),
        channel_external_id=cast(str | None, row["channel_external_id"]),
        duration_seconds=cast(int | None, row["duration_seconds"]),
        published_at=cast(datetime | None, row["published_at"]),
    )


def _subtitle_track_record(row: RowMapping) -> SubtitleTrackRecord:
    return SubtitleTrackRecord(
        id=cast(str, row["id"]),
        video_id=cast(str, row["video_id"]),
        language=cast(str, row["language"]),
        track_type=cast(str, row["kind"]),
        display_name=cast(str | None, row["display_name"]),
        is_original=cast(bool, row["is_original"]),
        source_format=cast(str | None, row["source_format"]),
        source_reference=cast(str | None, row["source_reference"]),
        availability=cast(str, row["availability"]),
    )


def _transcript_artifact_record(row: RowMapping) -> TranscriptArtifactRecord:
    return TranscriptArtifactRecord(
        id=cast(str, row["id"]),
        key=TranscriptArtifactKey(
            video_external_id=cast(str, row["video_external_id"]),
            artifact_type=cast(str, row["artifact_type"]),
            language=cast(str, row["language"]),
            track_type=cast(str, row["track_type"]),
            transcript_format=cast(str, row["transcript_format"]),
            schema_version=cast(str, row["schema_version"]),
        ),
        status=cast(str, row["status"]),
        integrity=cast(str, row["integrity"]),
        relative_path=cast(str | None, row["relative_path"]),
        size_bytes=cast(int | None, row["size_bytes"]),
        error_code=cast(str | None, row["error_code"]),
        created_at=cast(datetime, row["created_at"]),
        updated_at=cast(datetime, row["updated_at"]),
    )


def _media_artifact_record(row: RowMapping) -> MediaArtifactRecord:
    return MediaArtifactRecord(
        id=cast(str, row["id"]),
        key=MediaArtifactKey(
            video_external_id=cast(str, row["video_external_id"]),
            artifact_type=MediaArtifactType(cast(str, row["artifact_type"])),
            profile_key=cast(str, row["profile_key"]),
            target_container=cast(str, row["target_container"]),
            target_height=cast(int | None, row["target_height"]),
            target_fps=cast(float | None, row["target_fps"]),
            video_codec=cast(str | None, row["video_codec"]),
            audio_codec=cast(str | None, row["audio_codec"]),
            audio_bitrate_kbps=cast(int | None, row["audio_bitrate_kbps"]),
            format_selector=cast(str | None, row["format_selector"]),
            schema_version=cast(str, row["schema_version"]),
        ),
        status=cast(str, row["status"]),
        integrity=cast(str, row["integrity"]),
        relative_path=cast(str | None, row["relative_path"]),
        size_bytes=cast(int | None, row["size_bytes"]),
        error_code=cast(str | None, row["error_code"]),
        created_at=cast(datetime, row["created_at"]),
        updated_at=cast(datetime, row["updated_at"]),
    )


def _queue_job_record(row: RowMapping) -> QueueJobRecord:
    return QueueJobRecord(
        job=Job(
            id=JobId(cast(str, row["id"])),
            video_id=cast(str, row["video_external_id"]),
            title=cast(str, row["title"]),
            state=JobState(cast(str, row["status"])),
            queue_sequence=cast(int, row["queue_sequence"]),
        ),
        plan_version=cast(int, row["plan_version"]),
        plan_json=cast(str, row["plan_json"]),
        error_code=cast(str | None, row["error_code"]),
        error_message=cast(str | None, row["error_message"]),
        recovery_required=cast(bool, row["recovery_required"]),
        created_at=cast(datetime, row["created_at"]),
        updated_at=cast(datetime, row["updated_at"]),
        started_at=cast(datetime | None, row["started_at"]),
        completed_at=cast(datetime | None, row["completed_at"]),
    )


def _task_record(row: RowMapping) -> ArtifactTaskRecord:
    attempt = cast(int, row["attempts_started"])
    completed = cast(int | None, row["progress_bytes"])
    total = cast(int | None, row["progress_total_bytes"])
    speed = cast(float | None, row["progress_speed_bps"])
    eta = cast(float | None, row["progress_eta_seconds"])
    progress = None
    if attempt > 0 and any(value is not None for value in (completed, total, speed, eta)):
        progress = TaskProgress(attempt, completed, total, speed, eta)
    kind = ArtifactKind(cast(str, row["artifact_kind"]))
    return ArtifactTaskRecord(
        task=ArtifactTask(
            id=ArtifactTaskId(cast(str, row["id"])),
            job_id=JobId(cast(str, row["job_id"])),
            plan=PlanSnapshot(cast(int, row["plan_version"]), kind, cast(str, row["plan_json"])),
            state=ArtifactTaskState(cast(str, row["status"])),
            resource_class=ResourceClass(cast(str, row["resource_class"])),
            queue_sequence=cast(int, row["task_sequence"]),
            attempt_count=attempt,
            max_attempts=cast(int, row["max_attempts"]),
            retry_due_at=cast(datetime | None, row["retry_due_at"]),
            error_code=cast(str | None, row["error_code"]),
            error_message=cast(str | None, row["error_message"]),
        ),
        artifact_identity=cast(str | None, row["artifact_identity"]),
        execution_token=cast(str | None, row["execution_token"]),
        worker_id=cast(str | None, row["worker_id"]),
        progress=progress,
        relative_path=cast(str | None, row["relative_path"]),
        staging_path=cast(str | None, row["staging_path"]),
        external_code=cast(str | None, row["external_code"]),
        recovery_decision=cast(str | None, row["recovery_decision"]),
        technical_detail=cast(str | None, row["technical_detail"]),
        created_at=cast(datetime, row["created_at"]),
        updated_at=cast(datetime, row["updated_at"]),
        started_at=cast(datetime | None, row["started_at"]),
        completed_at=cast(datetime | None, row["completed_at"]),
    )


def _attempt_record(row: RowMapping) -> TaskAttemptRecord:
    return TaskAttemptRecord(
        id=cast(str, row["id"]),
        task_id=ArtifactTaskId(cast(str, row["task_id"])),
        attempt_number=cast(int, row["attempt_number"]),
        state=AttemptState(cast(str, row["status"])),
        execution_token=cast(str, row["execution_token"]),
        worker_id=cast(str | None, row["worker_id"]),
        started_at=cast(datetime, row["started_at"]),
        completed_at=cast(datetime | None, row["completed_at"]),
        error_code=cast(str | None, row["error_code"]),
        error_message=cast(str | None, row["error_message"]),
        external_code=cast(str | None, row["external_code"]),
    )


def _history_result(row: RowMapping) -> str:
    relative_path = cast(str | None, row["history_relative_path"])
    error_message = cast(str | None, row["history_error_message"])
    error_code = cast(str | None, row["history_error_code"])
    if relative_path:
        return relative_path
    if error_message:
        return error_message
    return error_code or ""


class QueueDatabaseTransaction:
    """Short transactional queue operations; never shared between worker threads."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def create_job(
        self,
        job: Job,
        tasks: Sequence[ArtifactTask],
        *,
        plan_version: int,
        plan_json: str,
        artifact_identities: Sequence[str | None] | None,
    ) -> QueueJobRecord:
        decoded_plan = json.loads(plan_json)
        if not isinstance(decoded_plan, dict) or isinstance(plan_version, bool) or plan_version < 1:
            raise ValueError("snapshot do job inválido")
        identities = artifact_identities or (None,) * len(tasks)
        if len(tasks) != len(identities) or not tasks:
            raise ValueError("job deve possuir subtarefas e identidades correspondentes")
        next_sequence = self._connection.execute(
            select(func.coalesce(func.max(JobRow.queue_sequence), 0) + 1)
        ).scalar_one()
        self._connection.execute(
            sqlite_insert(JobRow).values(
                id=job.id.value,
                queue_sequence=next_sequence,
                video_id=None,
                video_external_id=job.video_id,
                title=job.title,
                status=job.state.value,
                plan_version=plan_version,
                plan_json=plan_json,
                recovery_required=False,
            )
        )
        for sequence, (task, identity) in enumerate(zip(tasks, identities, strict=True), start=1):
            if task.job_id != job.id:
                raise ValueError("subtarefa pertence a outro job")
            self._connection.execute(
                sqlite_insert(ArtifactTaskRow).values(
                    id=task.id.value,
                    job_id=job.id.value,
                    task_sequence=sequence,
                    artifact_kind=task.artifact_kind.value,
                    resource_class=task.resource_class.value,
                    status=task.state.value,
                    plan_version=task.plan.schema_version,
                    plan_json=task.plan.payload_json,
                    artifact_identity=identity,
                    max_attempts=task.max_attempts,
                    attempts_started=task.attempt_count,
                    retry_due_at=task.retry_due_at,
                )
            )
        return self.get_job(job.id)

    def get_job(self, job_id: JobId) -> QueueJobRecord:
        row = (
            self._connection.execute(select(JobRow.__table__).where(JobRow.id == job_id.value))
            .mappings()
            .one()
        )
        return _queue_job_record(row)

    def get_task(self, task_id: ArtifactTaskId) -> ArtifactTaskRecord:
        row = (
            self._connection.execute(
                select(ArtifactTaskRow.__table__).where(ArtifactTaskRow.id == task_id.value)
            )
            .mappings()
            .one()
        )
        return _task_record(row)

    def claim_next_task(
        self,
        *,
        now: datetime,
        worker_id: str,
        allowed_resources: frozenset[ResourceClass] | None,
    ) -> ClaimedTask | None:
        eligible = [
            ResourceClass.NETWORK,
            ResourceClass.FFMPEG_LIGHT,
            ResourceClass.FFMPEG_HEAVY,
            ResourceClass.FILESYSTEM,
        ]
        if allowed_resources is not None:
            eligible = [resource for resource in eligible if resource in allowed_resources]
        if not eligible:
            return None
        running_same = ArtifactTaskRow.__table__.alias("running_same_identity")
        row = self._connection.execute(
            select(ArtifactTaskRow.id)
            .join(JobRow, JobRow.id == ArtifactTaskRow.job_id)
            .where(
                ArtifactTaskRow.status.in_(
                    (ArtifactTaskState.PENDING.value, ArtifactTaskState.READY.value)
                ),
                ArtifactTaskRow.resource_class.in_([resource.value for resource in eligible]),
                ArtifactTaskRow.attempts_started < ArtifactTaskRow.max_attempts,
                JobRow.status.in_((JobState.QUEUED.value, JobState.RUNNING.value)),
                JobRow.recovery_required.is_(False),
                or_(
                    ArtifactTaskRow.artifact_identity.is_(None),
                    ~exists(
                        select(running_same.c.id).where(
                            running_same.c.artifact_identity == ArtifactTaskRow.artifact_identity,
                            running_same.c.status == ArtifactTaskState.RUNNING.value,
                            running_same.c.id != ArtifactTaskRow.id,
                        )
                    ),
                ),
            )
            .order_by(JobRow.queue_sequence, ArtifactTaskRow.task_sequence)
            .limit(1)
        ).scalar_one_or_none()
        if row is None:
            return None
        token = str(uuid4())
        updated = self._connection.execute(
            update(ArtifactTaskRow)
            .where(
                ArtifactTaskRow.id == row,
                ArtifactTaskRow.status.in_(
                    (ArtifactTaskState.PENDING.value, ArtifactTaskState.READY.value)
                ),
            )
            .values(
                status=ArtifactTaskState.RUNNING.value,
                attempts_started=ArtifactTaskRow.attempts_started + 1,
                execution_token=token,
                worker_id=worker_id,
                retry_due_at=None,
                started_at=now,
                completed_at=None,
                progress_bytes=None,
                progress_total_bytes=None,
                progress_speed_bps=None,
                progress_eta_seconds=None,
                updated_at=now,
            )
        )
        if updated.rowcount != 1:
            return None
        task = self.get_task(ArtifactTaskId(row))
        attempt_id = str(uuid4())
        attempt_number = self._connection.execute(
            select(func.coalesce(func.max(AttemptRow.attempt_number), 0) + 1).where(
                AttemptRow.task_id == task.task.id.value
            )
        ).scalar_one()
        self._connection.execute(
            sqlite_insert(AttemptRow).values(
                id=attempt_id,
                job_id=task.task.job_id.value,
                task_id=task.task.id.value,
                # attempts_started is the retry-cycle counter and is reset by a
                # manual retry. History numbering remains monotonic so the
                # preserved records cannot collide with the new cycle.
                attempt_number=attempt_number,
                status=AttemptState.RUNNING.value,
                started_at=now,
                worker_id=worker_id,
                execution_token=token,
            )
        )
        self._connection.execute(
            update(JobRow)
            .where(JobRow.id == task.task.job_id.value, JobRow.status == JobState.QUEUED.value)
            .values(
                status=JobState.RUNNING.value,
                started_at=now,
                updated_at=now,
            )
        )
        attempt = self._attempt(attempt_id)
        return ClaimedTask(task, attempt)

    def _attempt(self, attempt_id: str) -> TaskAttemptRecord:
        row = (
            self._connection.execute(
                select(AttemptRow.__table__).where(AttemptRow.id == attempt_id)
            )
            .mappings()
            .one()
        )
        return _attempt_record(row)

    def finish_task_attempt(
        self,
        task_id: ArtifactTaskId,
        *,
        execution_token: str,
        target: ArtifactTaskState,
        attempt_state: AttemptState,
        now: datetime,
        retry_due_at: datetime | None,
        error_code: str | None,
        error_message: str | None,
        external_code: str | None,
        attempt_error_code: str | None,
        attempt_error_message: str | None,
        attempt_external_code: str | None,
        relative_path: str | None,
        technical_detail: str | None = None,
        attempt_technical_detail: str | None = None,
    ) -> ArtifactTaskRecord | None:
        current = self.get_task(task_id)
        if current.execution_token != execution_token or target not in valid_task_transitions(
            current.task.state
        ):
            return None
        task_result = self._connection.execute(
            update(ArtifactTaskRow)
            .where(
                ArtifactTaskRow.id == task_id.value,
                ArtifactTaskRow.execution_token == execution_token,
            )
            .values(
                status=target.value,
                execution_token=None,
                worker_id=None,
                retry_due_at=retry_due_at if target is ArtifactTaskState.RETRY_WAIT else None,
                error_code=error_code,
                error_message=error_message,
                external_code=external_code,
                technical_detail=(
                    attempt_technical_detail
                    if attempt_technical_detail is not None
                    else technical_detail
                ),
                relative_path=relative_path,
                completed_at=now if target in _TERMINAL_TASK_STATES else None,
                updated_at=now,
            )
        )
        if task_result.rowcount != 1:
            return None
        attempt_result = self._connection.execute(
            update(AttemptRow)
            .where(
                AttemptRow.task_id == task_id.value,
                AttemptRow.execution_token == execution_token,
                AttemptRow.status == AttemptState.RUNNING.value,
            )
            .values(
                status=attempt_state.value,
                completed_at=now,
                error_code=attempt_error_code if attempt_error_code is not None else error_code,
                error_message=(
                    attempt_error_message if attempt_error_message is not None else error_message
                ),
                external_code=(
                    attempt_external_code if attempt_external_code is not None else external_code
                ),
            )
        )
        if attempt_result.rowcount != 1:
            raise PersistenceError("Tentativa ativa ausente durante conclusão atômica.")
        self._aggregate_job(current.task.job_id, now)
        return self.get_task(task_id)

    def _aggregate_job(self, job_id: JobId, now: datetime) -> None:
        states = tuple(
            ArtifactTaskState(value)
            for value in self._connection.execute(
                select(ArtifactTaskRow.status).where(ArtifactTaskRow.job_id == job_id.value)
            ).scalars()
        )
        target = aggregate_job_state(states)
        self._connection.execute(
            update(JobRow)
            .where(JobRow.id == job_id.value)
            .values(
                status=target.value,
                completed_at=now if target in _TERMINAL_JOB_STATES else None,
                recovery_required=target is JobState.RECOVERING,
                updated_at=now,
            )
        )


_TERMINAL_TASK_STATES = frozenset(
    {
        ArtifactTaskState.COMPLETED,
        ArtifactTaskState.SKIPPED_DUPLICATE,
        ArtifactTaskState.FAILED,
        ArtifactTaskState.CANCELLED,
    }
)
_TERMINAL_JOB_STATES = frozenset(
    {JobState.COMPLETED, JobState.PARTIAL, JobState.FAILED, JobState.CANCELLED}
)
_CANCELLABLE_TASK_STATES = frozenset(
    {
        ArtifactTaskState.PENDING,
        ArtifactTaskState.READY,
        ArtifactTaskState.RETRY_WAIT,
        ArtifactTaskState.PAUSED,
        ArtifactTaskState.INTERRUPTED,
        ArtifactTaskState.RUNNING,
    }
)


def _require_aware(value: datetime) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("datetime da fila deve possuir timezone")


def _validate_page(offset: int, limit: int) -> None:
    if isinstance(offset, bool) or offset < 0:
        raise ValueError("offset inválido")
    if isinstance(limit, bool) or not 1 <= limit <= 10_000:
        raise ValueError("limite de página inválido")


class SqliteDatabaseGateway:
    def __init__(self, database_path: Path) -> None:
        self._path = database_path
        self._engine = create_engine(f"sqlite:///{database_path}", future=True)
        event.listen(self._engine, "connect", _enable_sqlite_foreign_keys)

    @property
    def engine(self) -> Engine:
        return self._engine

    @contextmanager
    def transaction(self) -> Iterator[TranscriptDatabaseTransaction]:
        """Group application persistence atomically without exposing SQLAlchemy to callers."""
        try:
            with self._engine.begin() as connection:
                yield TranscriptDatabaseTransaction(connection)
        except SQLAlchemyError as error:
            raise PersistenceError("Não foi possível persistir dados da aplicação.") from error

    def upsert_video(
        self,
        *,
        external_id: str,
        title: str | None = None,
        channel_external_id: str | None = None,
        duration_seconds: int | None = None,
        published_at: datetime | None = None,
    ) -> VideoRecord:
        with self.transaction() as transaction:
            return transaction.upsert_video(
                external_id=external_id,
                title=title,
                channel_external_id=channel_external_id,
                duration_seconds=duration_seconds,
                published_at=published_at,
            )

    def upsert_subtitle_tracks(
        self,
        *,
        video_external_id: str,
        tracks: Sequence[DiscoveredSubtitleTrack],
        mark_others_unavailable: bool = True,
    ) -> tuple[SubtitleTrackRecord, ...]:
        with self.transaction() as transaction:
            return transaction.upsert_subtitle_tracks(
                video_external_id=video_external_id,
                tracks=tracks,
                mark_others_unavailable=mark_others_unavailable,
            )

    def find_transcript_artifact(
        self, key: TranscriptArtifactKey
    ) -> TranscriptArtifactRecord | None:
        try:
            with self._engine.connect() as connection:
                return TranscriptDatabaseTransaction(connection).find_transcript_artifact(key)
        except SQLAlchemyError as error:
            raise PersistenceError(
                "Não foi possível consultar o artefato de transcrição."
            ) from error

    def register_transcript_artifact(
        self,
        key: TranscriptArtifactKey,
        *,
        relative_path: str,
        size_bytes: int,
    ) -> TranscriptArtifactRecord:
        with self.transaction() as transaction:
            return transaction.register_transcript_artifact(
                key, relative_path=relative_path, size_bytes=size_bytes
            )

    def update_transcript_artifact_state(
        self,
        key: TranscriptArtifactKey,
        *,
        status: str,
        integrity: str = "unknown",
        relative_path: str | None = None,
        size_bytes: int | None = None,
        error_code: str | None = None,
    ) -> TranscriptArtifactRecord:
        with self.transaction() as transaction:
            return transaction.update_transcript_artifact_state(
                key,
                status=status,
                integrity=integrity,
                relative_path=relative_path,
                size_bytes=size_bytes,
                error_code=error_code,
            )

    def mark_transcript_artifact_missing(
        self, key: TranscriptArtifactKey
    ) -> TranscriptArtifactRecord | None:
        with self.transaction() as transaction:
            return transaction.mark_transcript_artifact_missing(key)

    def mark_transcript_artifact_invalid(
        self, key: TranscriptArtifactKey
    ) -> TranscriptArtifactRecord | None:
        with self.transaction() as transaction:
            return transaction.mark_transcript_artifact_invalid(key)

    def find_media_artifact(self, key: MediaArtifactKey) -> MediaArtifactRecord | None:
        try:
            with self._engine.connect() as connection:
                return TranscriptDatabaseTransaction(connection).find_media_artifact(key)
        except SQLAlchemyError as error:
            raise PersistenceError("Não foi possível consultar o artefato de mídia.") from error

    def register_media_artifact(
        self,
        key: MediaArtifactKey,
        *,
        relative_path: str,
        size_bytes: int,
    ) -> MediaArtifactRecord:
        with self.transaction() as transaction:
            return transaction.register_media_artifact(
                key, relative_path=relative_path, size_bytes=size_bytes
            )

    def update_media_artifact_state(
        self,
        key: MediaArtifactKey,
        *,
        status: str,
        integrity: str = "unknown",
        relative_path: str | None = None,
        size_bytes: int | None = None,
        error_code: str | None = None,
    ) -> MediaArtifactRecord:
        with self.transaction() as transaction:
            return transaction.update_media_artifact_state(
                key,
                status=status,
                integrity=integrity,
                relative_path=relative_path,
                size_bytes=size_bytes,
                error_code=error_code,
            )

    def mark_media_artifact_missing(self, key: MediaArtifactKey) -> MediaArtifactRecord | None:
        with self.transaction() as transaction:
            return transaction.mark_media_artifact_missing(key)

    def mark_media_artifact_invalid(self, key: MediaArtifactKey) -> MediaArtifactRecord | None:
        with self.transaction() as transaction:
            return transaction.mark_media_artifact_invalid(key)

    def create_job(
        self,
        job: Job,
        tasks: Sequence[ArtifactTask],
        *,
        plan_version: int = 1,
        plan_json: str = "{}",
        artifact_identities: Sequence[str | None] | None = None,
    ) -> QueueJobRecord:
        try:
            with self._engine.begin() as connection:
                return QueueDatabaseTransaction(connection).create_job(
                    job,
                    tasks,
                    plan_version=plan_version,
                    plan_json=plan_json,
                    artifact_identities=artifact_identities,
                )
        except (SQLAlchemyError, ValueError, json.JSONDecodeError) as error:
            raise PersistenceError("Não foi possível criar o job da fila.") from error

    def get_job(self, job_id: JobId) -> QueueJobRecord | None:
        with self._engine.connect() as connection:
            row = (
                connection.execute(select(JobRow.__table__).where(JobRow.id == job_id.value))
                .mappings()
                .one_or_none()
            )
        return None if row is None else _queue_job_record(row)

    def get_task(self, task_id: ArtifactTaskId) -> ArtifactTaskRecord | None:
        with self._engine.connect() as connection:
            row = (
                connection.execute(
                    select(ArtifactTaskRow.__table__).where(ArtifactTaskRow.id == task_id.value)
                )
                .mappings()
                .one_or_none()
            )
        return None if row is None else _task_record(row)

    def list_jobs(self, *, offset: int = 0, limit: int = 200) -> tuple[QueueJobRecord, ...]:
        _validate_page(offset, limit)
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(JobRow.__table__).order_by(JobRow.queue_sequence).offset(offset).limit(limit)
            ).mappings()
            return tuple(_queue_job_record(row) for row in rows)

    def list_tasks(
        self, *, job_id: JobId | None = None, offset: int = 0, limit: int = 500
    ) -> tuple[ArtifactTaskRecord, ...]:
        _validate_page(offset, limit)
        statement = (
            select(ArtifactTaskRow.__table__)
            .join(JobRow)
            .order_by(JobRow.queue_sequence, ArtifactTaskRow.task_sequence)
        )
        if job_id is not None:
            statement = statement.where(ArtifactTaskRow.job_id == job_id.value)
        with self._engine.connect() as connection:
            rows = connection.execute(statement.offset(offset).limit(limit)).mappings()
            return tuple(_task_record(row) for row in rows)

    def list_task_summaries(
        self, *, offset: int = 0, limit: int = 200
    ) -> tuple[QueueTaskSummary, ...]:
        """Shape one UI page with two SQL statements, independent of page size."""
        _validate_page(offset, limit)
        successful = (
            ArtifactTaskState.COMPLETED.value,
            ArtifactTaskState.SKIPPED_DUPLICATE.value,
        )
        counts = (
            select(
                ArtifactTaskRow.job_id.label("summary_job_id"),
                func.count().label("summary_total"),
                func.sum(case((ArtifactTaskRow.status.in_(successful), 1), else_=0)).label(
                    "summary_completed"
                ),
            )
            .group_by(ArtifactTaskRow.job_id)
            .subquery()
        )
        statement = (
            select(
                ArtifactTaskRow.__table__,
                JobRow.title.label("summary_title"),
                counts.c.summary_total,
                counts.c.summary_completed,
            )
            .join(JobRow, JobRow.id == ArtifactTaskRow.job_id)
            .join(counts, counts.c.summary_job_id == ArtifactTaskRow.job_id)
            .order_by(JobRow.queue_sequence, ArtifactTaskRow.task_sequence)
            .offset(offset)
            .limit(limit)
        )
        with self._engine.connect() as connection:
            rows = tuple(connection.execute(statement).mappings())
        return tuple(
            QueueTaskSummary(
                _task_record(row),
                cast(str, row["summary_title"]),
                cast(int, row["summary_completed"]),
                cast(int, row["summary_total"]),
            )
            for row in rows
        )

    def list_history(
        self,
        filters: HistoryFilter,
        *,
        offset: int = 0,
        limit: int = 100,
    ) -> HistoryPage:
        """Return one bounded history page without materializing prior operations."""
        _validate_page(offset, limit)
        occurred_at = func.coalesce(
            ArtifactTaskRow.completed_at,
            ArtifactTaskRow.started_at,
            ArtifactTaskRow.updated_at,
        )
        conditions: list[ColumnElement[bool]] = []
        if filters.operation_id is not None:
            conditions.append(ArtifactTaskRow.id == filters.operation_id)
        search = filters.search.strip().casefold()
        if search:
            escaped_search = search.replace("\\", r"\\").replace("%", r"\%").replace("_", r"\_")
            pattern = f"%{escaped_search}%"
            conditions.append(
                or_(
                    func.lower(ArtifactTaskRow.id).like(pattern, escape="\\"),
                    func.lower(JobRow.title).like(pattern, escape="\\"),
                    func.lower(JobRow.video_external_id).like(pattern, escape="\\"),
                    func.lower(func.coalesce(ArtifactTaskRow.relative_path, "")).like(
                        pattern, escape="\\"
                    ),
                    func.lower(func.coalesce(ArtifactTaskRow.error_message, "")).like(
                        pattern, escape="\\"
                    ),
                    func.lower(func.coalesce(ArtifactTaskRow.error_code, "")).like(
                        pattern, escape="\\"
                    ),
                )
            )
        if filters.artifact_type is not None:
            conditions.append(ArtifactTaskRow.artifact_kind == filters.artifact_type)
        if filters.state is not None:
            conditions.append(ArtifactTaskRow.status == filters.state)
        if filters.started_from is not None:
            conditions.append(occurred_at >= filters.started_from)
        if filters.started_until is not None:
            conditions.append(occurred_at <= filters.started_until)

        base = ArtifactTaskRow.__table__.join(JobRow, JobRow.id == ArtifactTaskRow.job_id)
        count_statement = select(func.count()).select_from(base).where(*conditions)
        page_statement = (
            select(
                ArtifactTaskRow.id.label("history_operation_id"),
                JobRow.title.label("history_title"),
                JobRow.video_external_id.label("history_source"),
                ArtifactTaskRow.artifact_kind.label("history_artifact_type"),
                ArtifactTaskRow.status.label("history_state"),
                occurred_at.label("history_occurred_at"),
                ArtifactTaskRow.relative_path.label("history_relative_path"),
                ArtifactTaskRow.error_message.label("history_error_message"),
                ArtifactTaskRow.error_code.label("history_error_code"),
            )
            .select_from(base)
            .where(*conditions)
            .order_by(occurred_at.desc(), ArtifactTaskRow.id.desc())
            .offset(offset)
            .limit(limit)
        )
        try:
            with self._engine.connect() as connection:
                total = connection.execute(count_statement).scalar_one()
                rows = tuple(connection.execute(page_statement).mappings())
        except SQLAlchemyError as error:
            raise PersistenceError("Não foi possível consultar o histórico.") from error
        records = tuple(
            HistoryRecord(
                operation_id=cast(str, row["history_operation_id"]),
                title=cast(str, row["history_title"]),
                source=cast(str, row["history_source"]),
                artifact_type=cast(str, row["history_artifact_type"]),
                state=cast(str, row["history_state"]),
                occurred_at=cast(datetime, row["history_occurred_at"]),
                relative_path=cast(str | None, row["history_relative_path"]),
                result=_history_result(row),
            )
            for row in rows
        )
        return HistoryPage(offset=offset, total=total, records=records)

    def list_attempts(self, task_id: ArtifactTaskId) -> tuple[TaskAttemptRecord, ...]:
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(AttemptRow.__table__)
                .where(AttemptRow.task_id == task_id.value)
                .order_by(AttemptRow.attempt_number)
            ).mappings()
            return tuple(_attempt_record(row) for row in rows)

    def queue_progress(self) -> QueueProgress:
        pending_states = (
            ArtifactTaskState.PENDING.value,
            ArtifactTaskState.READY.value,
            ArtifactTaskState.RETRY_WAIT.value,
            ArtifactTaskState.PAUSED.value,
            ArtifactTaskState.INTERRUPTED.value,
        )
        with self._engine.connect() as connection:
            count_rows = connection.execute(
                select(ArtifactTaskRow.status, func.count()).group_by(ArtifactTaskRow.status)
            ).all()
            counts: dict[str, int] = {status: count for status, count in count_rows}
        pending = sum([int(counts.get(state, 0)) for state in pending_states])
        return QueueProgress(
            pending=pending,
            running=int(counts.get(ArtifactTaskState.RUNNING.value, 0)),
            completed=int(counts.get(ArtifactTaskState.COMPLETED.value, 0))
            + int(counts.get(ArtifactTaskState.SKIPPED_DUPLICATE.value, 0)),
            failed=int(counts.get(ArtifactTaskState.FAILED.value, 0)),
            cancelled=int(counts.get(ArtifactTaskState.CANCELLED.value, 0)),
        )

    def claim_next_task(
        self,
        *,
        now: datetime,
        worker_id: str,
        allowed_resources: frozenset[ResourceClass] | None = None,
    ) -> ClaimedTask | None:
        _require_aware(now)
        try:
            with self._engine.begin() as connection:
                return QueueDatabaseTransaction(connection).claim_next_task(
                    now=now, worker_id=worker_id, allowed_resources=allowed_resources
                )
        except SQLAlchemyError as error:
            raise PersistenceError("Não foi possível reservar a próxima subtarefa.") from error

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
        attempt_error_code: str | None = None,
        attempt_error_message: str | None = None,
        attempt_external_code: str | None = None,
        relative_path: str | None = None,
        staging_path: str | None = None,
    ) -> ArtifactTaskRecord | None:
        _require_aware(now)
        if any(
            target not in valid_task_transitions(state) and target is not state
            for state in expected
        ):
            raise PersistenceError("Transição persistente de subtarefa inválida.")
        conditions = [
            ArtifactTaskRow.id == task_id.value,
            ArtifactTaskRow.status.in_([state.value for state in expected]),
        ]
        if execution_token is not None:
            conditions.append(ArtifactTaskRow.execution_token == execution_token)
        values: dict[str, object] = {
            "status": target.value,
            "retry_due_at": retry_due_at if target is ArtifactTaskState.RETRY_WAIT else None,
            "error_code": error_code,
            "error_message": error_message,
            "external_code": external_code,
            "updated_at": now,
        }
        if relative_path is not None:
            values["relative_path"] = relative_path
        if staging_path is not None:
            values["staging_path"] = staging_path
        if target in _TERMINAL_TASK_STATES:
            values.update(execution_token=None, worker_id=None, completed_at=now)
        with self._engine.begin() as connection:
            result = connection.execute(update(ArtifactTaskRow).where(*conditions).values(**values))
            if result.rowcount != 1:
                return None
            transaction = QueueDatabaseTransaction(connection)
            task = transaction.get_task(task_id)
            transaction._aggregate_job(task.task.job_id, now)
            return transaction.get_task(task_id)

    def transition_job(
        self,
        job_id: JobId,
        *,
        expected: frozenset[JobState],
        target: JobState,
        now: datetime,
        error_code: str | None = None,
        error_message: str | None = None,
    ) -> QueueJobRecord | None:
        _require_aware(now)
        if any(
            target not in valid_job_transitions(state) and target is not state for state in expected
        ):
            raise PersistenceError("Transição persistente de job inválida.")
        values: dict[str, object] = {
            "status": target.value,
            "error_code": error_code,
            "error_message": error_message,
            "updated_at": now,
        }
        if target in _TERMINAL_JOB_STATES:
            values["completed_at"] = now
        with self._engine.begin() as connection:
            result = connection.execute(
                update(JobRow)
                .where(
                    JobRow.id == job_id.value,
                    JobRow.status.in_([state.value for state in expected]),
                )
                .values(**values)
            )
            if result.rowcount != 1:
                return None
            return QueueDatabaseTransaction(connection).get_job(job_id)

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
    ) -> TaskAttemptRecord | None:
        _require_aware(now)
        with self._engine.begin() as connection:
            result = connection.execute(
                update(AttemptRow)
                .where(
                    AttemptRow.task_id == task_id.value,
                    AttemptRow.execution_token == execution_token,
                    AttemptRow.status == AttemptState.RUNNING.value,
                )
                .values(
                    status=state.value,
                    completed_at=now,
                    error_code=error_code,
                    error_message=error_message,
                    external_code=external_code,
                )
            )
            if result.rowcount != 1:
                return None
            row = (
                connection.execute(
                    select(AttemptRow.__table__).where(
                        AttemptRow.task_id == task_id.value,
                        AttemptRow.execution_token == execution_token,
                    )
                )
                .mappings()
                .one()
            )
            return _attempt_record(row)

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
    ) -> ArtifactTaskRecord | None:
        _require_aware(now)
        with self._engine.begin() as connection:
            return QueueDatabaseTransaction(connection).finish_task_attempt(
                task_id,
                execution_token=execution_token,
                target=target,
                attempt_state=attempt_state,
                now=now,
                retry_due_at=retry_due_at,
                error_code=error_code,
                error_message=error_message,
                external_code=external_code,
                technical_detail=technical_detail,
                attempt_error_code=attempt_error_code,
                attempt_error_message=attempt_error_message,
                attempt_external_code=attempt_external_code,
                attempt_technical_detail=attempt_technical_detail,
                relative_path=relative_path,
            )

    def update_progress(
        self,
        task_id: ArtifactTaskId,
        *,
        execution_token: str,
        progress: TaskProgress,
        now: datetime,
    ) -> ArtifactTaskRecord | None:
        _require_aware(now)
        with self._engine.begin() as connection:
            row = (
                connection.execute(
                    select(ArtifactTaskRow.__table__).where(
                        ArtifactTaskRow.id == task_id.value,
                        ArtifactTaskRow.execution_token == execution_token,
                        ArtifactTaskRow.status == ArtifactTaskState.RUNNING.value,
                    )
                )
                .mappings()
                .one_or_none()
            )
            if row is None or cast(int, row["attempts_started"]) != progress.attempt:
                return None
            old = _task_record(row).progress
            if old is not None:
                old.advance(progress)
            connection.execute(
                update(ArtifactTaskRow)
                .where(
                    ArtifactTaskRow.id == task_id.value,
                    ArtifactTaskRow.execution_token == execution_token,
                )
                .values(
                    progress_bytes=progress.completed_bytes,
                    progress_total_bytes=progress.total_bytes,
                    progress_speed_bps=progress.speed_bytes_per_second,
                    progress_eta_seconds=progress.eta_seconds,
                    updated_at=now,
                )
            )
            return QueueDatabaseTransaction(connection).get_task(task_id)

    def release_due_retries(self, *, now: datetime) -> int:
        _require_aware(now)
        with self._engine.begin() as connection:
            result = connection.execute(
                update(ArtifactTaskRow)
                .where(
                    ArtifactTaskRow.status == ArtifactTaskState.RETRY_WAIT.value,
                    ArtifactTaskRow.retry_due_at <= now,
                )
                .values(status=ArtifactTaskState.READY.value, retry_due_at=None, updated_at=now)
            )
            return result.rowcount

    def cancel_task(self, task_id: ArtifactTaskId, *, now: datetime) -> bool:
        return self._cancel_where(ArtifactTaskRow.id == task_id.value, now) == 1

    def _cancel_where(self, condition: ColumnElement[bool], now: datetime) -> int:
        with self._engine.begin() as connection:
            task_ids = tuple(
                connection.execute(
                    select(ArtifactTaskRow.id).where(
                        condition,
                        ArtifactTaskRow.status.in_(
                            [state.value for state in _CANCELLABLE_TASK_STATES]
                        ),
                    )
                ).scalars()
            )
            if not task_ids:
                return 0
            connection.execute(
                update(AttemptRow)
                .where(
                    AttemptRow.task_id.in_(task_ids),
                    AttemptRow.status == AttemptState.RUNNING.value,
                )
                .values(
                    status=AttemptState.CANCELLED.value,
                    completed_at=now,
                    error_code="queue_cancelled",
                )
            )
            result = connection.execute(
                update(ArtifactTaskRow)
                .where(
                    condition,
                    ArtifactTaskRow.status.in_([state.value for state in _CANCELLABLE_TASK_STATES]),
                )
                .values(
                    status=ArtifactTaskState.CANCELLED.value,
                    error_code="queue_cancelled",
                    execution_token=None,
                    worker_id=None,
                    completed_at=now,
                    updated_at=now,
                )
            )
            job_ids = tuple(
                connection.execute(
                    select(ArtifactTaskRow.job_id).where(condition).distinct()
                ).scalars()
            )
            transaction = QueueDatabaseTransaction(connection)
            for value in job_ids:
                transaction._aggregate_job(JobId(value), now)
            return result.rowcount

    def cancel_job(self, job_id: JobId, *, now: datetime) -> int:
        return self._cancel_where(ArtifactTaskRow.job_id == job_id.value, now)

    def cancel_all(self, *, now: datetime) -> int:
        return self._cancel_where(true(), now)

    def manual_retry(self, task_id: ArtifactTaskId, *, now: datetime) -> bool:
        _require_aware(now)
        with self._engine.begin() as connection:
            result = connection.execute(
                update(ArtifactTaskRow)
                .where(
                    ArtifactTaskRow.id == task_id.value,
                    ArtifactTaskRow.status == ArtifactTaskState.FAILED.value,
                )
                .values(
                    status=ArtifactTaskState.READY.value,
                    attempts_started=0,
                    retry_due_at=None,
                    error_code=None,
                    error_message=None,
                    external_code=None,
                    execution_token=None,
                    worker_id=None,
                    updated_at=now,
                )
            )
            if result.rowcount != 1:
                return False
            task = QueueDatabaseTransaction(connection).get_task(task_id)
            connection.execute(
                update(JobRow)
                .where(JobRow.id == task.task.job_id.value)
                .values(
                    status=JobState.QUEUED.value,
                    completed_at=None,
                    error_code=None,
                    error_message=None,
                    updated_at=now,
                )
            )
            return True

    def interrupt_abandoned(self, *, now: datetime) -> int:
        """Startup barrier: atomically make abandoned work honest before scheduling."""
        _require_aware(now)
        with self._engine.begin() as connection:
            attempts = connection.execute(
                update(AttemptRow)
                .where(AttemptRow.status == AttemptState.RUNNING.value)
                .values(
                    status=AttemptState.INTERRUPTED.value,
                    completed_at=now,
                    error_code="interrupted",
                )
            )
            tasks = connection.execute(
                update(ArtifactTaskRow)
                .where(ArtifactTaskRow.status == ArtifactTaskState.RUNNING.value)
                .values(
                    status=ArtifactTaskState.INTERRUPTED.value,
                    execution_token=None,
                    worker_id=None,
                    error_code="interrupted",
                    updated_at=now,
                )
            )
            jobs = connection.execute(
                update(JobRow)
                .where(
                    or_(
                        JobRow.status.in_(
                            (
                                JobState.RUNNING.value,
                                JobState.PAUSING.value,
                                JobState.RECOVERING.value,
                            )
                        ),
                        JobRow.id.in_(
                            select(ArtifactTaskRow.job_id).where(
                                ArtifactTaskRow.status == ArtifactTaskState.INTERRUPTED.value
                            )
                        ),
                    )
                )
                .values(status=JobState.RECOVERING.value, recovery_required=True, updated_at=now)
            )
            return max(tasks.rowcount, attempts.rowcount, jobs.rowcount)

    def list_recovery_candidates(
        self, *, offset: int = 0, limit: int = 500
    ) -> tuple[RecoveryCandidate, ...]:
        _validate_page(offset, limit)
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(ArtifactTaskRow.__table__)
                .join(JobRow)
                .where(ArtifactTaskRow.status == ArtifactTaskState.INTERRUPTED.value)
                .order_by(JobRow.queue_sequence, ArtifactTaskRow.task_sequence)
                .offset(offset)
                .limit(limit)
            ).mappings()
            results = []
            for row in rows:
                task = _task_record(row)
                job_row = (
                    connection.execute(
                        select(JobRow.__table__).where(JobRow.id == task.task.job_id.value)
                    )
                    .mappings()
                    .one()
                )
                attempt_rows = connection.execute(
                    select(AttemptRow.__table__)
                    .where(AttemptRow.task_id == task.task.id.value)
                    .order_by(AttemptRow.attempt_number)
                ).mappings()
                results.append(
                    RecoveryCandidate(
                        _queue_job_record(job_row),
                        task,
                        tuple(_attempt_record(item) for item in attempt_rows),
                    )
                )
            return tuple(results)

    def set_recovery_decision(
        self, task_id: ArtifactTaskId, *, action: RecoveryAction, now: datetime
    ) -> ArtifactTaskRecord | None:
        target = (
            ArtifactTaskState.READY
            if action in (RecoveryAction.RESUME, RecoveryAction.RESTART)
            else ArtifactTaskState.CANCELLED
        )
        with self._engine.begin() as connection:
            result = connection.execute(
                update(ArtifactTaskRow)
                .where(
                    ArtifactTaskRow.id == task_id.value,
                    ArtifactTaskRow.status == ArtifactTaskState.INTERRUPTED.value,
                )
                .values(
                    status=target.value,
                    recovery_decision=action.value,
                    error_code=None if target is ArtifactTaskState.READY else "queue_cancelled",
                    staging_path=None
                    if action is RecoveryAction.RESTART
                    else ArtifactTaskRow.staging_path,
                    completed_at=now if target is ArtifactTaskState.CANCELLED else None,
                    updated_at=now,
                )
            )
            if result.rowcount != 1:
                return None
            transaction = QueueDatabaseTransaction(connection)
            task = transaction.get_task(task_id)
            unresolved = connection.execute(
                select(func.count())
                .select_from(ArtifactTaskRow)
                .where(
                    ArtifactTaskRow.job_id == task.task.job_id.value,
                    ArtifactTaskRow.status == ArtifactTaskState.INTERRUPTED.value,
                )
            ).scalar_one()
            if unresolved == 0:
                connection.execute(
                    update(JobRow)
                    .where(JobRow.id == task.task.job_id.value)
                    .values(recovery_required=False, status=JobState.QUEUED.value, updated_at=now)
                )
                transaction._aggregate_job(task.task.job_id, now)
            return transaction.get_task(task_id)

    def migrate(self) -> str:
        try:
            lock_path = self._path.with_name(f"{self._path.name}.migration.lock")
            with _MIGRATION_LOCK, _MigrationFileLock(lock_path):
                migration_resource = files("noxflow.adapters.database.migrations")
                with as_file(migration_resource) as migration_path:
                    config = Config()
                    config.set_main_option("script_location", str(migration_path))
                    config.set_main_option("sqlalchemy.url", f"sqlite:///{self._path}")
                    command.upgrade(config, "head")
            diagnostic = self.diagnose()
            if not diagnostic.available or diagnostic.revision is None:
                raise PersistenceError("O banco migrado não corresponde ao contrato esperado.")
            return diagnostic.revision
        except (OSError, SQLAlchemyError, CommandError, RuntimeError) as error:
            raise PersistenceError("Não foi possível migrar o banco de dados.") from error

    def current_revision(self) -> str | None:
        with self._engine.connect() as connection:
            return MigrationContext.configure(connection).get_current_revision()

    def diagnose(self) -> DatabaseDiagnostic:
        try:
            with self._engine.connect() as connection:
                if connection.exec_driver_sql("PRAGMA quick_check").scalar_one() != "ok":
                    return DatabaseDiagnostic(
                        False, None, None, "verificação de integridade SQLite reprovada"
                    )
                if connection.exec_driver_sql("PRAGMA foreign_key_check").first() is not None:
                    return DatabaseDiagnostic(False, None, None, "foreign keys inconsistentes")
                inspector = inspect(connection)
                tables = set(inspector.get_table_names())
                if not EXPECTED_COLUMNS.keys() <= tables:
                    return DatabaseDiagnostic(False, None, None, "esquema incompleto")
                for table, expected in EXPECTED_COLUMNS.items():
                    actual = {str(column["name"]) for column in inspector.get_columns(table)}
                    if not expected <= actual:
                        return DatabaseDiagnostic(False, None, None, "colunas incompatíveis")
                revision = MigrationContext.configure(connection).get_current_revision()
                schema_version = connection.execute(
                    text("SELECT schema_version FROM schema_info WHERE schema_name = 'noxflow'")
                ).scalar_one_or_none()
            compatible = revision == EXPECTED_REVISION and schema_version == EXPECTED_SCHEMA_VERSION
            return DatabaseDiagnostic(
                compatible,
                revision,
                schema_version,
                None if compatible else "revisão ou contrato incompatível",
            )
        except (OSError, SQLAlchemyError) as error:
            return DatabaseDiagnostic(False, None, None, type(error).__name__)

    def close(self) -> None:
        self._engine.dispose()


def transaction_probe(connection: Connection) -> None:
    """Small integration seam used to prove rollback behavior."""
    with connection.begin():
        connection.execute(text("INSERT INTO settings(key, value_json) VALUES ('probe', '{}')"))
        raise PersistenceError("rollback solicitado pelo teste")

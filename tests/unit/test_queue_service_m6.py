from __future__ import annotations

from concurrent.futures import Future
from datetime import UTC, date, datetime
from pathlib import Path
from threading import Event, Thread
from typing import cast

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from noxflow.adapters.database.gateway import SqliteDatabaseGateway
from noxflow.adapters.database.models import VideoRow
from noxflow.application.media import MediaResult, MediaResultState, MediaService
from noxflow.application.queue_artifacts import ArtifactQueueExecutor, _all_transcripts_outcome
from noxflow.application.queue_execution import (
    CancellationSignal,
    ExecutionContext,
    ExecutionOutcomeKind,
)
from noxflow.application.queue_recovery import RecoveryInspection
from noxflow.application.queue_scheduler import SchedulerSnapshot
from noxflow.application.queue_service import QueueService
from noxflow.application.queue_view import QueuePageSnapshot
from noxflow.application.review_intent import single_media_intent
from noxflow.application.transcripts import (
    BatchTranscriptPolicy,
    TranscriptResult,
    TranscriptResultState,
    TranscriptService,
)
from noxflow.domain.media import (
    MediaError,
    MediaErrorCode,
    MediaMetadata,
    MP3Bitrate,
    MP3Profile,
    VideoOutputPlan,
    VideoProfile,
    VideoProfileRequest,
)
from noxflow.domain.queue import (
    ArtifactKind,
    ArtifactTask,
    ArtifactTaskId,
    ArtifactTaskState,
    JobId,
    PlanSnapshot,
    RecoveryAction,
)
from noxflow.domain.source import SourceItem
from noxflow.domain.transcript import (
    SubtitleTrack,
    TrackType,
    TranscriptError,
    TranscriptErrorCode,
    TranscriptFormat,
)
from noxflow.ports.media_storage import MediaArtifactType
from noxflow.ports.queue import ArtifactTaskRecord, AttemptState


class StubScheduler:
    def __init__(self) -> None:
        self.wakes = 0
        self.paused = False
        self.recovery_complete = False
        self.started = False
        self.closed = False

    def wake(self) -> None:
        self.wakes += 1

    def mark_recovery_complete(self) -> None:
        self.recovery_complete = True

    def start(self) -> None:
        assert self.recovery_complete
        self.started = True

    def shutdown(self, *, timeout_seconds: float) -> bool:
        assert timeout_seconds == 8.0
        self.closed = True
        return True

    def pause(self) -> None:
        self.paused = True

    def resume(self) -> None:
        self.paused = False

    def snapshot(self) -> SchedulerSnapshot:
        return SchedulerSnapshot(
            self.started,
            self.paused,
            self.closed,
            self.recovery_complete,
            2,
            0,
            0,
        )


class FakeRecovery:
    def __init__(self, inspection: RecoveryInspection | None = None) -> None:
        self.inspection = inspection or RecoveryInspection()
        self.prepared = 0
        self.discarded: list[ArtifactTaskId] = []

    def prepare_recovery(self) -> None:
        self.prepared += 1

    def inspect(self, task: ArtifactTask) -> RecoveryInspection:
        return self.inspection

    def discard_staging(self, record: ArtifactTaskRecord) -> None:
        self.discarded.append(record.task.id)


def service(
    tmp_path: Path, *, recovery: FakeRecovery | None = None
) -> tuple[SqliteDatabaseGateway, StubScheduler, QueueService]:
    tmp_path.mkdir(parents=True, exist_ok=True)
    gateway = SqliteDatabaseGateway(tmp_path / "queue.sqlite3")
    gateway.migrate()
    scheduler = StubScheduler()
    value = QueueService(
        gateway,
        scheduler,  # type: ignore[arg-type]
        resolve_video_plan=lambda _video_id, _request: (plan(), ()),
        register_video=lambda video_id, title: gateway.upsert_video(
            external_id=video_id,
            title=title,
        ),
        recovery=recovery,
    )
    return gateway, scheduler, value


def metadata() -> MediaMetadata:
    return MediaMetadata(
        "abcdefghijk",
        "Título 😀",
        "Canal",
        date(2026, 8, 12),
        "https://example.invalid/watch?v=abcdefghijk",
        42.5,
        "https://example.invalid/thumb.jpg",
    )


def plan(*, transcode: bool = False) -> VideoOutputPlan:
    return VideoOutputPlan(
        VideoProfile.RESOLUTION,
        1080,
        "137",
        "140",
        "mp4",
        True,
        False,
        transcode,
        123_456,
        True,
        ("aviso",),
    )


def track() -> SubtitleTrack:
    return SubtitleTrack(
        "abcdefghijk",
        "pt-BR",
        "Português (Brasil)",
        TrackType.MANUAL,
        "vtt",
        "https://example.invalid/subtitle",
    )


def test_enqueue_media_serializes_exact_snapshot_resources_and_identities(tmp_path: Path) -> None:
    gateway, scheduler, queue = service(tmp_path)
    try:
        published_at = datetime(2026, 8, 12, tzinfo=UTC)
        gateway.upsert_video(
            external_id=metadata().video_id,
            title="Título anterior",
            channel_external_id="UC-existing-channel",
            duration_seconds=42,
            published_at=published_at,
        )
        job_id = queue.enqueue_media(
            metadata(),
            video_plan=plan(transcode=True),
            mp3_profile=MP3Profile(MP3Bitrate.KBPS_256, True, False),
            transcode_confirmed=True,
        )
        records = gateway.list_tasks(job_id=job_id)
        assert [record.task.artifact_kind for record in records] == [
            ArtifactKind.VIDEO,
            ArtifactKind.AUDIO,
        ]
        assert records[0].task.resource_class.value == "ffmpeg_heavy"
        assert records[1].task.resource_class.value == "ffmpeg_light"
        video_payload = records[0].task.plan.payload()
        audio_payload = records[1].task.plan.payload()
        assert video_payload["metadata"] == {
            "channel": "Canal",
            "duration_seconds": 42.5,
            "source_url": "https://example.invalid/watch?v=abcdefghijk",
            "thumbnail_url": "https://example.invalid/thumb.jpg",
            "title": "Título 😀",
            "upload_date": "2026-08-12",
            "video_id": "abcdefghijk",
        }
        assert video_payload["plan"]["profile"] == "resolution"
        assert video_payload["transcode_confirmed"] is True
        assert audio_payload["profile"] == {
            "bitrate": 256,
            "embed_metadata": True,
            "embed_thumbnail": False,
        }
        assert records[0].artifact_identity == "abcdefghijk:video:resolution:1080:mp4"
        assert records[1].artifact_identity == "abcdefghijk:audio:mp3:256"
        with Session(gateway.engine) as session:
            persisted_video = session.scalar(
                select(VideoRow).where(VideoRow.external_id == metadata().video_id)
            )
            assert persisted_video is not None
            assert persisted_video.title == metadata().title
            assert persisted_video.channel_external_id == "UC-existing-channel"
            assert persisted_video.duration_seconds == 42
            assert persisted_video.published_at == published_at
        assert scheduler.wakes == 1
    finally:
        queue.close()
        gateway.close()


def test_enqueue_rejects_empty_or_ambiguous_plan_without_persisting(tmp_path: Path) -> None:
    gateway, _scheduler, queue = service(tmp_path)
    try:
        with pytest.raises(ValueError, match="select"):
            queue.enqueue_media(metadata())
        with pytest.raises(ValueError, match="exact plan"):
            queue.enqueue_media(
                metadata(),
                video_plan=plan(),
                video_request=VideoProfileRequest(VideoProfile.RESOLUTION, 720),
            )
        assert gateway.list_jobs() == ()
    finally:
        queue.close()
        gateway.close()


def test_transcript_single_and_batch_snapshots_preserve_user_choice(tmp_path: Path) -> None:
    gateway, scheduler, queue = service(tmp_path)
    try:
        single = queue.enqueue_transcript(
            "abcdefghijk", "Título", track(), TranscriptFormat.MARKDOWN
        )
        items = (
            SourceItem("bbbbbbbbbbb", "B", position=1),
            SourceItem("ccccccccccc", "C", position=2),
        )
        batch = cast(
            Future[tuple[JobId, ...]],
            queue.enqueue_transcript_batch(
                items,
                BatchTranscriptPolicy(
                    TranscriptFormat.SRT,
                    "en",
                    TrackType.AUTOMATIC,
                    False,
                ),
            ),
        )
        job_ids = batch.result(timeout=2)
        single_payload = gateway.list_tasks(job_id=single)[0].task.plan.payload()
        assert single_payload["format"] == "markdown"
        assert single_payload["track"]["track_type"] == "manual"
        assert len(job_ids) == 2
        for job_id in job_ids:
            payload = gateway.list_tasks(job_id=job_id)[0].task.plan.payload()
            assert payload["policy"] == {
                "allow_same_language_type_fallback": False,
                "format": "srt",
                "language_code": "en",
                "language_mode": "preferred",
                "preferred_track_type": "automatic",
            }
        assert scheduler.wakes == 3
    finally:
        queue.close()
        gateway.close()


def test_media_batch_creates_persistent_jobs_without_executing_artifacts(tmp_path: Path) -> None:
    gateway, scheduler, queue = service(tmp_path)
    try:
        items = tuple(SourceItem(f"video{i:06d}", f"Vídeo {i}", position=i) for i in range(20))
        pending = cast(
            Future[tuple[JobId, ...]],
            queue.enqueue_media_batch(
                items,
                video_request=VideoProfileRequest(VideoProfile.COMPATIBILITY_MAX),
                mp3_profile=None,
            ),
        )
        jobs = pending.result(timeout=2)
        assert len(jobs) == 20
        assert len(gateway.list_jobs(limit=100)) == 20
        assert all(record.task.attempt_count == 0 for record in gateway.list_tasks(limit=100))
        assert scheduler.wakes == 20
    finally:
        queue.close()
        gateway.close()


def test_startup_recovery_gate_runs_before_scheduler_and_close_is_idempotent(
    tmp_path: Path,
) -> None:
    gateway, scheduler, queue = service(tmp_path)
    try:
        assert queue.recover_startup() == 0
        assert scheduler.recovery_complete and scheduler.started
        assert queue.close()
        assert queue.close()
        assert scheduler.closed
    finally:
        gateway.close()


def test_startup_reconciles_interrupted_final_before_opening_scheduler(tmp_path: Path) -> None:
    recovery = FakeRecovery()
    gateway, scheduler, queue = service(tmp_path, recovery=recovery)
    try:
        job_id = queue.enqueue_media(metadata(), video_plan=plan())
        task_record = gateway.list_tasks(job_id=job_id)[0]
        claim = gateway.claim_next_task(now=datetime(2026, 8, 12, tzinfo=UTC), worker_id="crashed")
        assert claim is not None
        recovery.inspection = RecoveryInspection(True, Path("Vídeos/final.mp4"), detail="íntegro")
        interrupted = queue.recover_startup()
        assert interrupted >= 1
        reconciled = gateway.get_task(task_record.task.id)
        assert reconciled is not None
        assert reconciled.task.state is ArtifactTaskState.COMPLETED
        assert reconciled.relative_path == "Vídeos/final.mp4"
        assert recovery.prepared == 1
        assert scheduler.started
    finally:
        queue.close()
        gateway.close()


def test_incomplete_recovery_requires_explicit_restart_and_discards_only_its_staging(
    tmp_path: Path,
) -> None:
    recovery = FakeRecovery(RecoveryInspection(detail="partial não é final"))
    gateway, _scheduler, queue = service(tmp_path, recovery=recovery)
    completed = Event()
    failures: list[str] = []
    try:
        job_id = queue.enqueue_media(metadata(), video_plan=plan())
        item = gateway.list_tasks(job_id=job_id)[0]
        assert (
            gateway.claim_next_task(now=datetime(2026, 8, 12, tzinfo=UTC), worker_id="crashed")
            is not None
        )
        queue.recover_startup()
        queue.resolve_recovery(
            item.task.id.value,
            RecoveryAction.RESTART,
            generation=1,
            completed=lambda _generation, _message: completed.set(),
            failed=lambda _generation, message: failures.append(message),
        )
        assert completed.wait(timeout=2)
        assert failures == []
        restarted = gateway.get_task(item.task.id)
        assert restarted is not None and restarted.task.state is ArtifactTaskState.READY
        assert recovery.discarded == [item.task.id]
    finally:
        queue.close()
        gateway.close()


def test_closed_facade_rejects_async_query_without_creating_new_worker(tmp_path: Path) -> None:
    gateway, _scheduler, queue = service(tmp_path)
    failed = Event()
    messages: list[str] = []

    def rejected(generation: int, message: str) -> None:
        messages.append(f"{generation}:{message}")
        failed.set()

    queue.close()
    queue.request_page(
        offset=0,
        limit=10,
        generation=7,
        completed=lambda _page: pytest.fail("closed facade completed a query"),
        failed=rejected,
    )
    assert failed.wait(timeout=1)
    assert messages == ["7:A fila já foi encerrada."]
    gateway.close()


def test_closed_service_rejects_direct_enqueue_without_touching_database(tmp_path: Path) -> None:
    gateway, _scheduler, queue = service(tmp_path)
    queue.close()

    with pytest.raises(RuntimeError, match="fila já foi encerrada"):
        queue.enqueue_media(metadata(), video_plan=plan())

    assert gateway.list_jobs() == ()
    gateway.close()


def test_review_intent_is_mapped_through_productive_queue_boundary(tmp_path: Path) -> None:
    gateway, _scheduler, queue = service(tmp_path)
    try:
        review = single_media_intent(metadata(), None, MP3Profile(), True, ())

        [job_id] = queue.enqueue_review(review)

        [task] = gateway.list_tasks(job_id=job_id)
        assert task.task.artifact_kind is ArtifactKind.AUDIO
    finally:
        queue.close()
        gateway.close()


def test_failed_task_technical_detail_reaches_the_queue_row_snapshot(tmp_path: Path) -> None:
    gateway, _scheduler, queue = service(tmp_path)
    try:
        job_id = queue.enqueue_media(metadata(), video_plan=plan())
        now = datetime(2026, 8, 12, tzinfo=UTC)
        claim = gateway.claim_next_task(now=now, worker_id="worker")
        assert claim is not None
        detail = "ERROR: [youtube] abcdefghijk: Requested format is not available"
        message = "O yt-dlp não conseguiu obter a mídia planejada."
        assert (
            gateway.finish_task_attempt(
                claim.task.task.id,
                execution_token=claim.attempt.execution_token,
                target=ArtifactTaskState.FAILED,
                attempt_state=AttemptState.FAILED,
                now=now,
                error_code="quality_unavailable",
                error_message=message,
                technical_detail=detail,
                attempt_error_code="quality_unavailable",
                attempt_error_message=message,
                attempt_technical_detail=detail,
            )
            is not None
        )

        completed_event = Event()
        pages: list[QueuePageSnapshot] = []

        def on_completed(page: QueuePageSnapshot) -> None:
            pages.append(page)
            completed_event.set()

        queue.request_page(
            offset=0,
            limit=10,
            generation=1,
            completed=on_completed,
            failed=lambda _generation, error_message: pytest.fail(error_message),
        )
        assert completed_event.wait(timeout=2)
        [row] = pages[0].rows
        assert row.short_error == message
        assert row.technical_detail == detail
        assert job_id.value == claim.task.task.job_id.value
    finally:
        queue.close()
        gateway.close()


def test_close_reports_incomplete_scheduler_cleanup(tmp_path: Path) -> None:
    gateway, scheduler, queue = service(tmp_path)
    results = iter((False, True))
    scheduler.shutdown = lambda *, timeout_seconds: next(results)  # type: ignore[method-assign]
    try:
        assert queue.close() is False
        assert queue.close() is True
        assert queue.close() is True
    finally:
        gateway.close()


def test_close_waits_until_running_query_stops_using_repository(tmp_path: Path) -> None:
    gateway, _scheduler, queue = service(tmp_path)
    query_started = Event()
    release_query = Event()
    close_finished = Event()
    close_results: list[bool] = []
    original = gateway.list_task_summaries

    def blocking_query(*, offset: int = 0, limit: int = 100) -> object:
        query_started.set()
        assert release_query.wait(timeout=2)
        return original(offset=offset, limit=limit)

    gateway.list_task_summaries = blocking_query  # type: ignore[method-assign,assignment]
    queue.request_page(
        offset=0,
        limit=10,
        generation=1,
        completed=lambda _page: None,
        failed=lambda _generation, message: pytest.fail(message),
    )
    assert query_started.wait(timeout=1)

    def close() -> None:
        close_results.append(queue.close())
        close_finished.set()

    closer = Thread(target=close)
    closer.start()
    try:
        assert not close_finished.wait(timeout=0.05)
        release_query.set()
        assert close_finished.wait(timeout=2)
        assert close_results == [True]
    finally:
        release_query.set()
        closer.join(timeout=2)
        gateway.close()


class FakeMediaService:
    def __init__(self, result: MediaResult) -> None:
        self.result = result
        self.cancelled = False

    def prepare(self) -> None:
        return

    def discover_formats(self, video_id: str) -> tuple[object, ...]:
        assert video_id == "abcdefghijk"
        return ()

    def generate_video(self, *args: object, **kwargs: object) -> MediaResult:
        return self.result

    def generate_mp3(self, *args: object, **kwargs: object) -> MediaResult:
        return self.result

    def cancel(self) -> None:
        self.cancelled = True


def execution_context() -> ExecutionContext:
    return ExecutionContext(1, "token", CancellationSignal(), lambda _progress: None)


def test_artifact_executor_round_trips_persisted_video_plan(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "executor.sqlite3")
    gateway.migrate()
    output = MediaResult(
        metadata(), MediaArtifactType.VIDEO, MediaResultState.COMPLETED, Path("Vídeos/final.mp4")
    )
    fake = FakeMediaService(output)
    executor = ArtifactQueueExecutor(
        lambda: cast(MediaService, fake),
        lambda: cast(TranscriptService, fake),
    )
    queue_gateway, _scheduler, queue = service(tmp_path / "service")
    try:
        job_id = queue.enqueue_media(metadata(), video_plan=plan(), transcode_confirmed=False)
        persisted = queue_gateway.list_tasks(job_id=job_id)[0].task
        outcome = executor.execute(persisted, execution_context())
        assert outcome.kind is ExecutionOutcomeKind.COMPLETED
        assert outcome.relative_path == "Vídeos/final.mp4"
    finally:
        queue.close()
        queue_gateway.close()
        gateway.close()


def test_artifact_executor_rejects_malformed_persisted_plan_without_tools(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "invalid-executor.sqlite3")
    gateway.migrate()
    task = ArtifactTask(
        ArtifactTaskId("invalid-task"),
        JobId("invalid-job"),
        PlanSnapshot.from_payload(ArtifactKind.VIDEO, {"metadata": {}}),
    )
    try:
        outcome = ArtifactQueueExecutor(
            lambda: cast(MediaService, object()),
            lambda: cast(TranscriptService, object()),
        ).execute(task, execution_context())
        assert outcome.kind is ExecutionOutcomeKind.FAILED
        assert outcome.failure is not None and outcome.failure.error_code == "invalid_plan"
    finally:
        gateway.close()


@pytest.mark.parametrize(
    ("kind", "error"),
    [
        (ArtifactKind.VIDEO, MediaError(MediaErrorCode.CANCELLED, "cancelado")),
        (
            ArtifactKind.TRANSCRIPT,
            TranscriptError(TranscriptErrorCode.CANCELLED, "cancelado"),
        ),
    ],
)
def test_artifact_executor_maps_adapter_cancellation_errors_to_cancelled(
    kind: ArtifactKind, error: Exception
) -> None:
    class CancellingService:
        def prepare(self) -> None:
            raise error

        def cancel(self) -> None:
            return

    payload = (
        {"metadata": {"video_id": "abcdefghijk", "title": "T"}}
        if kind is ArtifactKind.VIDEO
        else {"video_id": "abcdefghijk", "title": "T"}
    )
    task = ArtifactTask(
        ArtifactTaskId(f"cancel-{kind.value}"),
        JobId("cancel-job"),
        PlanSnapshot.from_payload(kind, payload),
    )
    service = CancellingService()
    outcome = ArtifactQueueExecutor(
        lambda: cast(MediaService, service),
        lambda: cast(TranscriptService, service),
    ).execute(task, execution_context())
    assert outcome.kind is ExecutionOutcomeKind.CANCELLED


def test_all_languages_queue_outcome_aggregates_every_generated_track() -> None:
    completed = TranscriptResult(
        "abcdefghijk",
        "Título",
        TranscriptResultState.COMPLETED,
        relative_path=Path("Transcricoes/pt-BR/result.txt"),
    )
    duplicate = TranscriptResult(
        "abcdefghijk",
        "Título",
        TranscriptResultState.DUPLICATE,
        relative_path=Path("Transcricoes/en/result.txt"),
    )

    mixed = _all_transcripts_outcome((completed, duplicate))
    duplicates = _all_transcripts_outcome((duplicate, duplicate))

    assert mixed.kind is ExecutionOutcomeKind.COMPLETED
    assert mixed.relative_path is None
    assert duplicates.kind is ExecutionOutcomeKind.SKIPPED_DUPLICATE
    assert duplicates.relative_path is None

"""Application facade for persistent queue submission, recovery, and Qt snapshots."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock
from typing import Any

from noxflow.application.queue_recovery import (
    ArtifactRecoveryInspector,
    RecoveryInspection,
    RecoveryPreparation,
)
from noxflow.application.queue_scheduler import QueueScheduler
from noxflow.application.queue_view import (
    ActionCompleted,
    OperationFailed,
    QueueCountersSnapshot,
    QueuePageSnapshot,
    QueueRowSnapshot,
    RecoveryRowSnapshot,
    RecoverySnapshot,
)
from noxflow.application.review_intent import (
    EnqueueMediaCommand,
    EnqueueTranscriptBatchCommand,
    EnqueueTranscriptCommand,
    ReviewIntent,
    ReviewIntentMapper,
)
from noxflow.application.transcripts import BatchLanguageMode, BatchTranscriptPolicy
from noxflow.domain.media import (
    MediaFormat,
    MediaMetadata,
    MP3Profile,
    VideoOutputPlan,
    VideoProfileRequest,
)
from noxflow.domain.queue import (
    ArtifactKind,
    ArtifactTask,
    ArtifactTaskId,
    ArtifactTaskState,
    Job,
    JobId,
    PlanSnapshot,
    RecoveryAction,
    ResourceClass,
)
from noxflow.domain.source import SourceItem
from noxflow.domain.transcript import SubtitleTrack, TranscriptFormat
from noxflow.ports.queue import QueueRepository, QueueTaskSummary, RecoveryCandidate


class QueueService:
    """Own queue lifecycle and expose only quick or callback-based operations."""

    PLAN_VERSION = 1

    def __init__(
        self,
        repository: QueueRepository,
        scheduler: QueueScheduler,
        *,
        resolve_video_plan: Callable[
            [str, VideoProfileRequest], tuple[VideoOutputPlan, tuple[MediaFormat, ...]]
        ]
        | None = None,
        register_video: Callable[[str, str], object] | None = None,
        recovery: ArtifactRecoveryInspector | None = None,
    ) -> None:
        self._repository = repository
        self._scheduler = scheduler
        self._queries = ThreadPoolExecutor(max_workers=1, thread_name_prefix="noxflow-queue-ui")
        self._submissions = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="noxflow-queue-submit"
        )
        self._resolve_video_plan = resolve_video_plan
        self._register_video = register_video
        self._recovery_inspector = recovery
        self._close_lock = Lock()
        self._closed = False
        self._close_clean: bool | None = None
        self._close_in_progress = False

    def recover_startup(self) -> int:
        """Make abandoned executions honest before opening the dispatch gate."""
        interrupted = self._repository.interrupt_abandoned(now=datetime.now(UTC))
        if self._recovery_inspector is not None:
            if isinstance(self._recovery_inspector, RecoveryPreparation):
                self._recovery_inspector.prepare_recovery()
            candidates: list[RecoveryCandidate] = []
            offset = 0
            while page := self._repository.list_recovery_candidates(offset=offset, limit=500):
                candidates.extend(page)
                offset += len(page)
            for candidate in candidates:
                inspection = self._recovery_inspector.inspect(candidate.task.task)
                if inspection.completed and inspection.relative_path is not None:
                    self._repository.transition_task(
                        candidate.task.task.id,
                        expected=frozenset({ArtifactTaskState.INTERRUPTED}),
                        target=ArtifactTaskState.COMPLETED,
                        now=datetime.now(UTC),
                        relative_path=inspection.relative_path.as_posix(),
                    )
        self._scheduler.mark_recovery_complete()
        self._scheduler.start()
        return interrupted

    def close(self) -> bool:
        with self._close_lock:
            if self._close_clean is True:
                return True
            if self._close_in_progress:
                return False
            first_close = not self._closed
            self._closed = True
            self._close_in_progress = True
        clean = self._scheduler.shutdown(timeout_seconds=8.0)
        # Once close returns, no facade-owned executor may still reach the
        # repository. Pending work is cancelled and an already-running call is
        # joined before the database owner is allowed to dispose the gateway.
        if first_close:
            self._queries.shutdown(wait=True, cancel_futures=True)
            self._submissions.shutdown(wait=True, cancel_futures=True)
        with self._close_lock:
            self._close_clean = clean
            self._close_in_progress = False
        return clean

    def enqueue_media(
        self,
        metadata: MediaMetadata,
        *,
        video_plan: VideoOutputPlan | None = None,
        video_request: VideoProfileRequest | None = None,
        mp3_profile: MP3Profile | None = None,
        transcode_confirmed: bool = False,
        formats: Sequence[MediaFormat] = (),
    ) -> JobId:
        plans: list[tuple[PlanSnapshot, ResourceClass, str]] = []
        if video_plan is not None and video_request is not None:
            raise ValueError("use an exact plan or a profile request, not both")
        if video_plan is not None:
            payload = {
                "metadata": _metadata_payload(metadata),
                "plan": _json_value(asdict(video_plan)),
                "formats": [_json_value(asdict(item)) for item in formats],
                "transcode_confirmed": transcode_confirmed,
            }
            resource = (
                ResourceClass.FFMPEG_HEAVY
                if video_plan.needs_video_transcode
                else ResourceClass.FFMPEG_LIGHT
                if (
                    video_plan.needs_merge
                    or video_plan.needs_remux
                    or video_plan.needs_audio_transcode
                )
                else ResourceClass.NETWORK
            )
            identity = (
                f"{metadata.video_id}:video:{video_plan.profile.value}:"
                f"{video_plan.target_height}:{video_plan.output_container}"
            )
            plans.append(
                (PlanSnapshot.from_payload(ArtifactKind.VIDEO, payload), resource, identity)
            )
        elif video_request is not None:
            payload = {
                "metadata": _metadata_payload(metadata),
                "request": _json_value(asdict(video_request)),
                "transcode_confirmed": transcode_confirmed,
            }
            identity = (
                f"{metadata.video_id}:video:{video_request.profile.value}:"
                f"{video_request.target_height or 'auto'}"
            )
            # The exact planner result is resolved from current real formats in
            # the attempt; hold the heavy slot conservatively for profile plans.
            plans.append(
                (
                    PlanSnapshot.from_payload(ArtifactKind.VIDEO, payload),
                    ResourceClass.FFMPEG_HEAVY,
                    identity,
                )
            )
        if mp3_profile is not None:
            payload = {
                "metadata": _metadata_payload(metadata),
                "profile": _json_value(asdict(mp3_profile)),
            }
            identity = f"{metadata.video_id}:audio:mp3:{int(mp3_profile.bitrate)}"
            plans.append(
                (
                    PlanSnapshot.from_payload(ArtifactKind.AUDIO, payload),
                    ResourceClass.FFMPEG_LIGHT,
                    identity,
                )
            )
        return self._enqueue(metadata.video_id, metadata.title, plans)

    def enqueue_media_batch(
        self,
        items: Sequence[SourceItem],
        *,
        video_request: VideoProfileRequest | None,
        mp3_profile: MP3Profile | None,
        transcode_confirmed: bool = False,
    ) -> object:
        with self._close_lock:
            self._ensure_open_locked()
            return self._submissions.submit(
                self._enqueue_media_batch_sync,
                tuple(items),
                video_request=video_request,
                mp3_profile=mp3_profile,
                transcode_confirmed=transcode_confirmed,
            )

    def _enqueue_media_batch_sync(
        self,
        items: Sequence[SourceItem],
        *,
        video_request: VideoProfileRequest | None,
        mp3_profile: MP3Profile | None,
        transcode_confirmed: bool = False,
    ) -> tuple[JobId, ...]:
        planned = tuple(items)
        jobs = []
        for item in planned:
            self._ensure_open()
            plan = None
            formats: tuple[MediaFormat, ...] = ()
            if video_request is not None:
                if self._resolve_video_plan is None:
                    raise ValueError("A resolução de planos de vídeo não está configurada.")
                plan, formats = self._resolve_video_plan(item.video_id, video_request)
            jobs.append(
                self.enqueue_media(
                    _metadata_from_source(item),
                    video_plan=plan,
                    mp3_profile=mp3_profile,
                    transcode_confirmed=transcode_confirmed,
                    formats=formats,
                )
            )
        return tuple(jobs)

    def submit_media_batch(
        self,
        items: Sequence[SourceItem],
        *,
        video_request: VideoProfileRequest | None,
        mp3_profile: MP3Profile | None,
        transcode_confirmed: bool = False,
    ) -> object:
        return self.enqueue_media_batch(
            items,
            video_request=video_request,
            mp3_profile=mp3_profile,
            transcode_confirmed=transcode_confirmed,
        )

    def enqueue_transcript(
        self,
        video_id: str,
        title: str,
        track: SubtitleTrack,
        output_format: TranscriptFormat,
    ) -> JobId:
        payload = {
            "video_id": video_id,
            "title": title,
            "format": output_format.value,
            "track": {
                "language_code": track.language_code,
                "language_name": track.language_name,
                "track_type": track.track_type.value,
                "source_format": track.source_format,
                "source_reference": track.source_reference,
            },
        }
        identity = (
            f"{video_id}:transcript:{track.language_code}:{track.track_type.value}:"
            f"{output_format.value}"
        )
        plan = PlanSnapshot.from_payload(ArtifactKind.TRANSCRIPT, payload)
        return self._enqueue(video_id, title, [(plan, ResourceClass.NETWORK, identity)])

    def enqueue_review(self, intent: ReviewIntent) -> tuple[JobId, ...]:
        """Persist every command from one immutable review snapshot through the queue."""
        result: list[JobId] = []
        for command in ReviewIntentMapper().to_enqueue_plan(intent).commands:
            if isinstance(command, EnqueueMediaCommand):
                result.append(
                    self.enqueue_media(
                        command.metadata,
                        video_plan=command.video_plan,
                        mp3_profile=command.mp3_profile,
                        transcode_confirmed=command.transcode_confirmed,
                        formats=command.formats,
                    )
                )
            elif isinstance(command, EnqueueTranscriptCommand):
                result.append(
                    self.enqueue_transcript(
                        command.video_id,
                        command.title,
                        command.track,
                        command.output_format,
                    )
                )
            elif isinstance(command, EnqueueTranscriptBatchCommand):
                result.extend(self._enqueue_transcript_batch_sync(command.items, command.policy))
        return tuple(result)

    def enqueue_transcript_batch(
        self,
        items: Sequence[SourceItem],
        policy: BatchTranscriptPolicy,
    ) -> object:
        with self._close_lock:
            self._ensure_open_locked()
            return self._submissions.submit(
                self._enqueue_transcript_batch_sync, tuple(items), policy
            )

    def _enqueue_transcript_batch_sync(
        self, items: Sequence[SourceItem], policy: BatchTranscriptPolicy
    ) -> tuple[JobId, ...]:
        planned = tuple(items)
        policy_payload = _json_value(asdict(policy))
        jobs = []
        for item in planned:
            self._ensure_open()
            payload = {
                "video_id": item.video_id,
                "title": item.title,
                "policy": policy_payload,
            }
            language = (
                "all-languages"
                if policy.language_mode is BatchLanguageMode.ALL
                else policy.language_code or "default-pt"
            )
            identity = (
                f"{item.video_id}:transcript:{language}:"
                f"{policy.preferred_track_type.value}:{policy.format.value}"
            )
            plan = PlanSnapshot.from_payload(ArtifactKind.TRANSCRIPT, payload)
            jobs.append(
                self._enqueue(
                    item.video_id,
                    item.title,
                    [(plan, ResourceClass.NETWORK, identity)],
                )
            )
        return tuple(jobs)

    def submit_transcript_batch(
        self, items: Sequence[SourceItem], policy: BatchTranscriptPolicy
    ) -> object:
        return self.enqueue_transcript_batch(items, policy)

    def _enqueue(
        self,
        video_id: str,
        title: str,
        plans: Sequence[tuple[PlanSnapshot, ResourceClass, str]],
    ) -> JobId:
        self._ensure_open()
        if not plans:
            raise ValueError("select at least one artifact")
        job_id = JobId.new()
        raw_tasks = tuple(
            ArtifactTask(
                ArtifactTaskId.new(),
                job_id,
                plan,
                state=ArtifactTaskState.READY,
                resource_class=resource,
                queue_sequence=index,
            )
            for index, (plan, resource, _identity) in enumerate(plans)
        )
        inspections = tuple(
            self._recovery_inspector.inspect(task)
            if self._recovery_inspector is not None
            else RecoveryInspection()
            for task in raw_tasks
        )
        tasks = tuple(
            ArtifactTask(
                task.id,
                task.job_id,
                task.plan,
                state=(
                    ArtifactTaskState.SKIPPED_DUPLICATE
                    if inspection.completed
                    else ArtifactTaskState.READY
                ),
                resource_class=task.resource_class,
                queue_sequence=task.queue_sequence,
            )
            for task, inspection in zip(raw_tasks, inspections, strict=True)
        )
        job_plan = PlanSnapshot.from_payload(
            plans[0][0].artifact_kind,
            {"task_plans": [dict(plan.payload()) for plan, _resource, _identity in plans]},
        )
        with self._close_lock:
            if self._closed:
                raise RuntimeError("A fila já foi encerrada.")
            if self._register_video is not None:
                self._register_video(video_id, title)
            self._repository.create_job(
                Job(job_id, video_id, title),
                tasks,
                plan_version=self.PLAN_VERSION,
                plan_json=job_plan.payload_json,
                artifact_identities=tuple(identity for _plan, _resource, identity in plans),
            )
            for task, inspection in zip(tasks, inspections, strict=True):
                if inspection.completed and inspection.relative_path is not None:
                    self._repository.transition_task(
                        task.id,
                        expected=frozenset({ArtifactTaskState.SKIPPED_DUPLICATE}),
                        target=ArtifactTaskState.SKIPPED_DUPLICATE,
                        now=datetime.now(UTC),
                        relative_path=inspection.relative_path.as_posix(),
                    )
        self._scheduler.wake()
        return job_id

    def _ensure_open(self) -> None:
        with self._close_lock:
            self._ensure_open_locked()

    def _ensure_open_locked(self) -> None:
        if self._closed:
            raise RuntimeError("A fila já foi encerrada.")

    # QueueUiFacade -----------------------------------------------------
    def request_page(
        self,
        *,
        offset: int,
        limit: int,
        generation: int,
        completed: Callable[[QueuePageSnapshot], None],
        failed: OperationFailed,
    ) -> None:
        self._submit(generation, failed, lambda: self._page(offset, limit, generation), completed)

    def request_recovery(
        self,
        *,
        generation: int,
        completed: Callable[[RecoverySnapshot], None],
        failed: OperationFailed,
    ) -> None:
        self._submit(generation, failed, lambda: self._recovery(generation), completed)

    def pause_queue(
        self, *, generation: int, completed: ActionCompleted, failed: OperationFailed
    ) -> None:
        self._action(generation, failed, completed, self._scheduler.pause, "Fila pausada.")

    def resume_queue(
        self, *, generation: int, completed: ActionCompleted, failed: OperationFailed
    ) -> None:
        self._action(generation, failed, completed, self._scheduler.resume, "Fila retomada.")

    def cancel_job(
        self,
        job_id: str,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None:
        self._action(
            generation,
            failed,
            completed,
            lambda: self._scheduler.cancel_job(JobId(job_id)),
            "Item cancelado.",
        )

    def cancel_task(
        self,
        task_id: str,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None:
        self._action(
            generation,
            failed,
            completed,
            lambda: self._scheduler.cancel_task(ArtifactTaskId(task_id)),
            "Artefato cancelado.",
        )

    def cancel_all(
        self, *, generation: int, completed: ActionCompleted, failed: OperationFailed
    ) -> None:
        self._action(generation, failed, completed, self._scheduler.cancel_all, "Fila cancelada.")

    def manual_retry(
        self,
        task_id: str,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None:
        self._action(
            generation,
            failed,
            completed,
            lambda: self._scheduler.retry_task(ArtifactTaskId(task_id)),
            "Nova tentativa enfileirada.",
        )

    def resolve_recovery(
        self,
        task_id: str,
        action: RecoveryAction,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None:
        def resolve() -> None:
            record = self._repository.get_task(ArtifactTaskId(task_id))
            inspection = (
                self._recovery_inspector.inspect(record.task)
                if self._recovery_inspector is not None and record is not None
                else RecoveryInspection()
            )
            if action is RecoveryAction.RESUME and not inspection.resumable:
                raise ValueError(
                    "Esta operação não oferece retomada parcial segura; use Reiniciar."
                )
            if (
                self._recovery_inspector is not None
                and record is not None
                and action
                in {
                    RecoveryAction.RESTART,
                    RecoveryAction.CANCEL,
                }
            ):
                self._recovery_inspector.discard_staging(record)
            updated = self._repository.set_recovery_decision(
                ArtifactTaskId(task_id), action=action, now=datetime.now(UTC)
            )
            if updated is None:
                raise ValueError("A subtarefa não está mais aguardando recuperação.")
            self._scheduler.wake()

        message = (
            "Subtarefa reiniciada." if action is RecoveryAction.RESTART else "Subtarefa cancelada."
        )
        self._action(generation, failed, completed, resolve, message)

    def _page(self, offset: int, limit: int, generation: int) -> QueuePageSnapshot:
        tasks = self._repository.list_task_summaries(offset=offset, limit=limit)
        progress = self._repository.queue_progress()
        rows = tuple(self._row(summary) for summary in tasks)
        total = (
            progress.pending
            + progress.running
            + progress.completed
            + progress.failed
            + progress.cancelled
        )
        counters = QueueCountersSnapshot(
            progress.pending,
            progress.running,
            progress.completed,
            progress.failed,
            progress.cancelled,
        )
        return QueuePageSnapshot(
            generation,
            offset,
            max(total, offset + len(rows)),
            rows,
            counters,
            self._scheduler.snapshot().paused,
        )

    def _row(self, summary: QueueTaskSummary) -> QueueRowSnapshot:
        record = summary.record
        return QueueRowSnapshot(
            record.task.job_id.value,
            record.task.id.value,
            summary.job_title,
            record.task.artifact_kind,
            record.task.state,
            record.task.attempt_count,
            record.task.max_attempts,
            record.progress,
            record.task.error_message,
            record.technical_detail,
            summary.completed_artifacts,
            summary.total_artifacts,
        )

    def _recovery(self, generation: int) -> RecoverySnapshot:
        candidates = self._repository.list_recovery_candidates(limit=500)
        return RecoverySnapshot(
            generation,
            tuple(_recovery_row(item, self._recovery_inspector) for item in candidates),
        )

    def _action(
        self,
        generation: int,
        failed: OperationFailed,
        completed: ActionCompleted,
        operation: Callable[[], object],
        message: str,
    ) -> None:
        self._submit(generation, failed, operation, lambda _value: completed(generation, message))

    def _submit(
        self,
        generation: int,
        failed: OperationFailed,
        operation: Callable[[], Any],
        completed: Callable[[Any], None],
    ) -> None:
        with self._close_lock:
            if self._closed:
                failed(generation, "A fila já foi encerrada.")
                return
            future = self._queries.submit(operation)

        def done() -> None:
            try:
                completed(future.result())
            except Exception as error:
                failed(generation, str(error) or "Falha ao operar a fila.")

        future.add_done_callback(lambda _future: done())


def _metadata_payload(metadata: MediaMetadata) -> dict[str, object]:
    return {
        "video_id": metadata.video_id,
        "title": metadata.title,
        "channel": metadata.channel,
        "upload_date": metadata.upload_date.isoformat() if metadata.upload_date else None,
        "source_url": metadata.source_url,
        "duration_seconds": metadata.duration_seconds,
        "thumbnail_url": metadata.thumbnail_url,
    }


def _metadata_from_source(item: SourceItem) -> MediaMetadata:
    return MediaMetadata(
        item.video_id,
        item.title,
        upload_date=item.upload_date,
        source_url=item.url,
        duration_seconds=item.duration_seconds,
    )


def _json_value(value: Any) -> Any:
    if hasattr(value, "value"):
        return _json_value(value.value)
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_value(item) for item in value]
    return value


def _recovery_row(
    candidate: RecoveryCandidate, inspector: ArtifactRecoveryInspector | None
) -> RecoveryRowSnapshot:
    task = candidate.task.task
    inspection = (
        inspector.inspect(candidate.task.task) if inspector is not None else RecoveryInspection()
    )
    return RecoveryRowSnapshot(
        candidate.job.job.id.value,
        task.id.value,
        candidate.job.job.title,
        task.artifact_kind,
        task.state,
        task.attempt_count,
        inspection.detail
        or "A tentativa anterior foi interrompida. O temporário não é considerado concluído.",
        resumable=inspection.resumable,
    )

from __future__ import annotations

import os
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from threading import Event
from typing import cast

from noxflow.adapters.database.gateway import SqliteDatabaseGateway
from noxflow.adapters.media.ffmpeg import FFmpegMediaProcessor
from noxflow.application.queue_execution import ExecutionContext, TaskExecutionOutcome
from noxflow.application.queue_policy import ConcurrencyPolicy
from noxflow.application.queue_scheduler import QueueScheduler
from noxflow.domain.media import MediaError, MediaErrorCode
from noxflow.domain.queue import (
    ArtifactKind,
    ArtifactTask,
    ArtifactTaskId,
    ArtifactTaskState,
    Job,
    JobId,
    PlanSnapshot,
    ResourceClass,
)


class _RealFFmpegExecutor:
    """Keep a real owned FFmpeg active until scheduler shutdown cancels it."""

    def __init__(self, ffmpeg: Path) -> None:
        self.processor = FFmpegMediaProcessor(ffmpeg_command=str(ffmpeg))
        self.started = Event()

    def execute(self, task: ArtifactTask, context: ExecutionContext) -> TaskExecutionOutcome:
        del task
        context.on_cancel(self.processor.cancel)
        try:
            self.started.set()
            self.processor._run(
                [
                    str(self.processor._ffmpeg_command),
                    "-nostdin",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-re",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=160x90:rate=25",
                    "-f",
                    "null",
                    "-",
                ],
                timeout=60,
                error_code=MediaErrorCode.FFMPEG_FAILED,
            )
        except MediaError as error:
            if error.code is MediaErrorCode.CANCELLED:
                return TaskExecutionOutcome.cancelled()
            raise
        return TaskExecutionOutcome.completed()


class _BlockingCancelExecutor:
    def __init__(self) -> None:
        self.started = Event()
        self.release = Event()

    def execute(self, task: ArtifactTask, context: ExecutionContext) -> TaskExecutionOutcome:
        del task
        context.on_cancel(self._wait_for_release)
        self.started.set()
        self.release.wait(timeout=2)
        return TaskExecutionOutcome.cancelled()

    def _wait_for_release(self) -> None:
        self.release.wait(timeout=2)


def _wait_for_owned_process(
    processor: FFmpegMediaProcessor, *, timeout: float = 5.0
) -> subprocess.Popen[bytes]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        with processor._lock:
            process = processor._process
        if process is not None and process.poll() is None:
            return process
        Event().wait(0.01)
    raise AssertionError("FFmpeg did not become active before the timeout")


def _process_group_exists(process_group_id: int) -> bool:
    kill_process_group = cast(Callable[[int, int], None], vars(os)["killpg"])
    try:
        kill_process_group(process_group_id, 0)
    except ProcessLookupError:
        return False
    return True


def test_scheduler_shutdown_reaps_owned_real_ffmpeg_process(
    tmp_path: Path,
    ffmpeg_tools: tuple[Path, Path],
) -> None:
    ffmpeg, _ffprobe = ffmpeg_tools
    gateway = SqliteDatabaseGateway(tmp_path / "shutdown-real-ffmpeg.sqlite3")
    gateway.migrate()
    task = ArtifactTask(
        ArtifactTaskId("m71-real-ffmpeg"),
        JobId("m71-real-job"),
        PlanSnapshot.from_payload(ArtifactKind.VIDEO, {"probe": True}),
        resource_class=ResourceClass.FFMPEG_HEAVY,
    )
    gateway.create_job(Job(task.job_id, "m71-video", "M7.1 shutdown"), [task])
    executor = _RealFFmpegExecutor(ffmpeg)
    scheduler = QueueScheduler(
        gateway,
        executor,
        concurrency=ConcurrencyPolicy(limit=1),
        poll_interval_seconds=0.01,
    )
    scheduler.mark_recovery_complete()
    scheduler.start()

    try:
        assert executor.started.wait(timeout=2)
        process = _wait_for_owned_process(executor.processor)
        pid = process.pid
        assert pid > 0
        assert process.poll() is None
        process_group_id: int | None = None
        if os.name == "posix":
            get_process_group_id = cast(Callable[[int], int], vars(os)["getpgid"])
            process_group_id = get_process_group_id(pid)
            assert process_group_id == pid
            assert _process_group_exists(process_group_id)

        shutdown_started = time.monotonic()
        assert scheduler.shutdown(timeout_seconds=5)
        assert time.monotonic() - shutdown_started < 5

        record = gateway.get_task(task.id)
        assert record is not None
        assert record.task.state is ArtifactTaskState.INTERRUPTED
        assert record.task.error_code == "interrupted"
        assert scheduler.snapshot().active_workers == 0
        assert process.pid == pid
        assert process.poll() is not None
        if process_group_id is not None:
            assert not _process_group_exists(process_group_id)
    finally:
        scheduler.shutdown(timeout_seconds=5)
        gateway.close()


def test_shutdown_budget_includes_blocking_cancel_callback(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "shutdown-blocking-callback.sqlite3")
    gateway.migrate()
    task = ArtifactTask(
        ArtifactTaskId("m71-blocking-cancel"),
        JobId("m71-blocking-job"),
        PlanSnapshot.from_payload(ArtifactKind.VIDEO, {"probe": True}),
    )
    gateway.create_job(Job(task.job_id, "m71-video", "M7.1 bounded shutdown"), [task])
    executor = _BlockingCancelExecutor()
    scheduler = QueueScheduler(
        gateway,
        executor,
        concurrency=ConcurrencyPolicy(limit=1),
        poll_interval_seconds=0.01,
    )
    scheduler.mark_recovery_complete()
    scheduler.start()
    assert executor.started.wait(timeout=2)

    started = time.monotonic()
    assert not scheduler.shutdown(timeout_seconds=0.03)
    assert time.monotonic() - started < 0.5

    record = gateway.get_task(task.id)
    assert record is not None
    assert record.task.state is ArtifactTaskState.INTERRUPTED
    executor.release.set()
    try:
        deadline = time.monotonic() + 2
        while scheduler.snapshot().active_workers and time.monotonic() < deadline:
            Event().wait(0.01)
        assert scheduler.snapshot().active_workers == 0
    finally:
        scheduler.shutdown(timeout_seconds=2)
        gateway.close()

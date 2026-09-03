from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QObject, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices

from noxflow.adapters.database.gateway import SqliteDatabaseGateway
from noxflow.adapters.diagnostics.system import SystemDiagnosticCollector
from noxflow.adapters.filesystem.config_store import JsonConfigurationStore
from noxflow.adapters.filesystem.instance_lock import InstanceLock
from noxflow.adapters.filesystem.logging import configure_logging
from noxflow.adapters.filesystem.media_storage import FilesystemMediaStorage
from noxflow.adapters.filesystem.paths import QtPathProvider
from noxflow.adapters.filesystem.queue_recovery import FilesystemQueueRecovery
from noxflow.adapters.filesystem.transcript_storage import FilesystemTranscriptStorage
from noxflow.adapters.media.ffmpeg import FFmpegMediaProcessor
from noxflow.adapters.media.tooling import CancellableToolInspector
from noxflow.adapters.media.ytdlp_media import YtDlpMediaDownloader
from noxflow.adapters.media.ytdlp_source import YtDlpSourceAnalyzer
from noxflow.adapters.media.ytdlp_transcript import YtDlpTranscriptSource
from noxflow.adapters.media.ytdlp_video import YtDlpVideoAnalyzer
from noxflow.application.diagnostics import RunDiagnostics
from noxflow.application.format_planner import FormatPlanner
from noxflow.application.history import HistoryService
from noxflow.application.media import MediaService
from noxflow.application.queue_artifacts import ArtifactQueueExecutor
from noxflow.application.queue_policy import ConcurrencyPolicy
from noxflow.application.queue_scheduler import QueueScheduler
from noxflow.application.queue_service import QueueService
from noxflow.application.settings import SettingsService
from noxflow.application.source_analysis import SourceAnalysis
from noxflow.application.transcripts import TranscriptService
from noxflow.application.video_analysis import VideoAnalysis
from noxflow.config.models import AppConfig, AppPaths
from noxflow.domain.media import MediaFormat, VideoOutputPlan, VideoProfileRequest
from noxflow.domain.selection import SelectionModel
from noxflow.ports.foundation import PathProvider


@dataclass(slots=True)
class Foundation:
    paths: AppPaths
    config: AppConfig
    database: SqliteDatabaseGateway
    diagnostics: RunDiagnostics
    video_analysis: VideoAnalysis
    source_analysis: SourceAnalysis
    transcripts: TranscriptService
    media: MediaService
    queue: QueueService
    selection: SelectionModel
    history: HistoryService
    settings: SettingsService
    path_opener: _LocalPathOpener
    instance_lock: InstanceLock
    _closed: bool = field(default=False, init=False, repr=False)

    def close(self) -> bool:
        if self._closed:
            return True
        if not self.queue.close():
            # Keep the database and process lock alive until process teardown:
            # an uncooperative artifact executor may still own application services.
            return False
        self._closed = True
        try:
            self.history.close()
            self.diagnostics.cancel()
            self.video_analysis.cancel()
            self.source_analysis.cancel()
            self.transcripts.cancel()
            self.media.cancel()
            self.database.close()
        finally:
            self.instance_lock.release()
        return True


def build_foundation(path_provider: PathProvider | None = None) -> Foundation:
    base_paths = (path_provider or QtPathProvider()).resolve()
    instance_lock = InstanceLock(base_paths.data / "instance.lock")
    instance_lock.acquire()
    try:
        return _build_foundation(base_paths, instance_lock)
    except Exception:
        instance_lock.release()
        raise


def _build_foundation(base_paths: AppPaths, instance_lock: InstanceLock) -> Foundation:
    configure_logging(base_paths.logs, AppConfig().log_level.value)
    config_store = JsonConfigurationStore()
    config = config_store.load(base_paths.config / "config.json")
    paths = base_paths.with_results(config.effective_destination(base_paths.results))
    configure_logging(paths.logs, config.log_level.value)
    database = SqliteDatabaseGateway(paths.database)
    try:
        database.migrate()
    except Exception:
        database.close()
        raise
    collector = SystemDiagnosticCollector(CancellableToolInspector())
    diagnostics = RunDiagnostics(collector, database, paths)
    video_analysis = VideoAnalysis(YtDlpVideoAnalyzer())
    source_analysis = SourceAnalysis(YtDlpSourceAnalyzer())
    transcripts = TranscriptService(
        YtDlpTranscriptSource(),
        FilesystemTranscriptStorage(paths),
        database,
    )
    media = MediaService(
        YtDlpMediaDownloader(),
        FFmpegMediaProcessor(),
        FilesystemMediaStorage(paths),
        database,
    )
    selection = SelectionModel()
    queue_scheduler = QueueScheduler(
        database,
        ArtifactQueueExecutor(
            lambda: MediaService(
                YtDlpMediaDownloader(),
                FFmpegMediaProcessor(),
                FilesystemMediaStorage(paths),
                database,
            ),
            lambda: TranscriptService(
                YtDlpTranscriptSource(),
                FilesystemTranscriptStorage(paths),
                database,
            ),
        ),
        concurrency=ConcurrencyPolicy(limit=config.queue_concurrency),
    )

    def resolve_video_plan(
        video_id: str, request: VideoProfileRequest
    ) -> tuple[VideoOutputPlan, tuple[MediaFormat, ...]]:
        downloader = YtDlpMediaDownloader()
        downloader.prepare()
        formats = downloader.discover_formats(video_id)
        return FormatPlanner().plan(formats, request), formats

    queue = QueueService(
        database,
        queue_scheduler,
        resolve_video_plan=resolve_video_plan,
        register_video=lambda video_id, title: database.upsert_video(
            external_id=video_id,
            title=title,
        ),
        recovery=FilesystemQueueRecovery(paths, database),
    )
    queue.recover_startup()
    settings = SettingsService(
        config_store,
        paths.config / "config.json",
        base_paths.results,
        queue_scheduler.set_concurrency,
    )
    path_opener = _LocalPathOpener()
    history = HistoryService(
        database,
        paths.results,
        open_file=path_opener.request,
        open_folder=path_opener.request,
    )
    return Foundation(
        paths,
        config,
        database,
        diagnostics,
        video_analysis,
        source_analysis,
        transcripts,
        media,
        queue,
        selection,
        history,
        settings,
        path_opener,
        instance_lock,
    )


class _LocalPathOpener(QObject):
    """Marshal local-path opening from application workers to the Qt GUI thread."""

    requested = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.requested.connect(self._open)

    def request(self, path: Path) -> None:
        self.requested.emit(str(path))

    @Slot(str)
    def _open(self, path: str) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))

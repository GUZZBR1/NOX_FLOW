from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

import pytest

from noxflow.application.format_planner import FormatPlanner
from noxflow.application.media import (
    MediaBatchRequest,
    MediaResult,
    MediaResultState,
    MediaService,
)
from noxflow.domain.media import (
    MediaError,
    MediaErrorCode,
    MediaFormat,
    MediaMetadata,
    MP3Profile,
    VideoOutputPlan,
    VideoProfile,
    VideoProfileRequest,
)
from noxflow.ports.media_download import DownloadedMediaStreams, DownloadProgress
from noxflow.ports.media_processing import (
    MediaExpectation,
    MediaInspection,
    MediaProbe,
    MediaProcessingRequest,
    ProcessingResult,
    ToolPreflight,
)
from noxflow.ports.media_storage import (
    MediaArtifactInspection,
    MediaArtifactKey,
    MediaArtifactRecord,
    MediaArtifactType,
    MediaDestination,
    MediaIntegrityState,
    MediaPublicationResult,
    MediaPublicationState,
    MediaSpaceCheck,
    MediaSpaceEstimate,
    MediaStagingArea,
)

FORMATS = (
    MediaFormat("137", "mp4", height=1080, fps=30, video_codec="h264", filesize=1000),
    MediaFormat("140", "m4a", audio_codec="aac", filesize=100),
)


class FakeDownloader:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.prepared = 0
        self.cancelled = 0
        self.discoveries: list[str] = []
        self.video_downloads: list[str] = []
        self.audio_downloads: list[str] = []
        self.thumbnail_downloads: list[str] = []

    def prepare(self) -> None:
        self.prepared += 1

    def cancel(self) -> None:
        self.cancelled += 1

    def discover_formats(self, video_id: str) -> tuple[MediaFormat, ...]:
        self.discoveries.append(video_id)
        return FORMATS

    def download_video_streams(
        self,
        video_id: str,
        plan: VideoOutputPlan,
        staging_directory: Path,
        *,
        is_cancelled: Callable[[], bool],
        on_progress: Callable[[DownloadProgress], None] | None = None,
    ) -> DownloadedMediaStreams:
        self.video_downloads.append(video_id)
        video = staging_directory / "video.mp4"
        video.write_bytes(b"video")
        audio = None
        if plan.audio_format_id is not None:
            audio = staging_directory / "audio.m4a"
            audio.write_bytes(b"audio")
        return DownloadedMediaStreams(video, audio)

    def download_audio_stream(
        self,
        video_id: str,
        format_id: str,
        staging_directory: Path,
        *,
        is_cancelled: Callable[[], bool],
        on_progress: Callable[[DownloadProgress], None] | None = None,
    ) -> Path:
        self.audio_downloads.append(format_id)
        path = staging_directory / "audio.m4a"
        path.write_bytes(b"audio")
        return path

    def download_thumbnail(
        self,
        video_id: str,
        staging_directory: Path,
        *,
        is_cancelled: Callable[[], bool],
    ) -> Path:
        self.thumbnail_downloads.append(video_id)
        path = staging_directory / "cover.jpg"
        path.write_bytes(b"cover")
        return path


class FakeProcessor:
    def __init__(self) -> None:
        self.preflights: list[tuple[bool, bool]] = []
        self.requests: list[MediaProcessingRequest] = []
        self.expectations: list[MediaExpectation] = []
        self.cancelled = 0
        self.reset_count = 0

    def preflight(
        self, *, require_ffmpeg: bool = True, require_ffprobe: bool = True
    ) -> ToolPreflight:
        self.preflights.append((require_ffmpeg, require_ffprobe))
        return ToolPreflight(
            Path("ffmpeg"), Path("ffprobe"), "ffmpeg version fake", "ffprobe version fake"
        )

    def process(self, request: MediaProcessingRequest) -> ProcessingResult:
        self.requests.append(request)
        request.output_path.write_bytes(b"verified media")
        return ProcessingResult(
            request.output_path,
            thumbnail_embedded=request.thumbnail_path is not None,
        )

    def verify(self, path: Path, expectation: MediaExpectation) -> MediaInspection:
        self.expectations.append(expectation)
        return MediaInspection(
            path.is_file(),
            path,
            MediaProbe((expectation.container,), 1.0, path.stat().st_size, None, ()),
        )

    def cancel(self) -> None:
        self.cancelled += 1

    def reset(self) -> None:
        self.reset_count += 1


class FakeStorage:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.space_requirements: list[MediaSpaceEstimate] = []
        self.cleaned = 0
        self.inspection = MediaIntegrityState.MISSING

    def check_space(self, estimate: MediaSpaceEstimate) -> MediaSpaceCheck:
        return MediaSpaceCheck(10**12, estimate.required_bytes, estimate.exact)

    def require_space(self, estimate: MediaSpaceEstimate) -> MediaSpaceCheck:
        self.space_requirements.append(estimate)
        return self.check_space(estimate)

    def checkpoint_space(self, minimum_free_bytes: int) -> int:
        return 10**12

    def create_staging(self, key: MediaArtifactKey) -> MediaStagingArea:
        path = self.root / key.identity_key
        path.mkdir(parents=True)
        return MediaStagingArea(key.identity_key, path)

    def inspect(
        self, relative_path: Path, *, expected_size: int, verifier: Callable[[Path], bool]
    ) -> MediaArtifactInspection:
        if self.inspection is MediaIntegrityState.DUPLICATE:
            existing = self.root / "existing.media"
            existing.write_bytes(b"existing")
            assert verifier(existing)
        return MediaArtifactInspection(self.inspection, relative_path, expected_size)

    def publish(
        self,
        staging: MediaStagingArea,
        source: Path,
        key: MediaArtifactKey,
        destination: MediaDestination,
        *,
        verifier: Callable[[Path], bool],
        is_cancelled: Callable[[], bool] | None = None,
    ) -> MediaPublicationResult:
        assert verifier(source)
        relative = Path("published") / source.name
        return MediaPublicationResult(
            MediaPublicationState.PUBLISHED, relative, source.stat().st_size
        )

    def cleanup(self, staging: MediaStagingArea | None = None) -> None:
        self.cleaned += 1


class FakeRegistry:
    def __init__(self) -> None:
        self.records: list[tuple[MediaArtifactKey, str, int]] = []
        self.existing: MediaArtifactRecord | None = None
        self.marked_missing = 0
        self.marked_invalid = 0

    def find_media_artifact(self, key: MediaArtifactKey) -> MediaArtifactRecord | None:
        return self.existing

    def register_media_artifact(
        self, key: MediaArtifactKey, *, relative_path: str, size_bytes: int
    ) -> MediaArtifactRecord:
        self.records.append((key, relative_path, size_bytes))
        raise_on_unexpected_record_access = None
        assert raise_on_unexpected_record_access is None
        return self.existing  # type: ignore[return-value]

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
        assert self.existing is not None
        return self.existing

    def mark_media_artifact_missing(self, key: MediaArtifactKey) -> MediaArtifactRecord | None:
        self.marked_missing += 1
        return self.existing

    def mark_media_artifact_invalid(self, key: MediaArtifactKey) -> MediaArtifactRecord | None:
        self.marked_invalid += 1
        return self.existing


@pytest.fixture
def service_parts(
    tmp_path: Path,
) -> tuple[MediaService, FakeDownloader, FakeProcessor, FakeStorage, FakeRegistry]:
    downloader = FakeDownloader(tmp_path)
    processor = FakeProcessor()
    storage = FakeStorage(tmp_path)
    registry = FakeRegistry()
    service = MediaService(downloader, processor, storage, registry)
    return service, downloader, processor, storage, registry


def metadata(video_id: str = "abcdefghijk") -> MediaMetadata:
    return MediaMetadata(video_id, f"Video {video_id}", duration_seconds=1)


def test_generate_video_runs_exact_plan_then_verifies_and_registers(
    service_parts: tuple[MediaService, FakeDownloader, FakeProcessor, FakeStorage, FakeRegistry],
) -> None:
    service, downloader, processor, storage, registry = service_parts
    plan = FormatPlanner().plan(FORMATS, VideoProfileRequest())

    result = service.generate_video(metadata(), plan, formats=FORMATS)

    assert result.state is MediaResultState.COMPLETED
    assert downloader.video_downloads == ["abcdefghijk"]
    assert processor.requests[0].video_plan == plan
    assert registry.records[0][0].format_selector == "137+140"
    assert storage.cleaned == 1


def test_generate_video_requires_explicit_transcode_confirmation_before_preflight(
    service_parts: tuple[MediaService, FakeDownloader, FakeProcessor, FakeStorage, FakeRegistry],
) -> None:
    service, downloader, processor, _storage, _registry = service_parts
    formats = (
        MediaFormat("vp9", "webm", height=1080, video_codec="vp9"),
        MediaFormat("aac", "m4a", audio_codec="aac"),
    )
    plan = FormatPlanner().plan(formats, VideoProfileRequest())

    with pytest.raises(MediaError) as raised:
        service.generate_video(metadata(), plan, formats=formats)

    assert raised.value.code is MediaErrorCode.TRANSCODE_REQUIRED
    assert downloader.video_downloads == []
    assert processor.preflights == []


def test_progressive_video_is_verified_and_published_without_ffmpeg_processing(
    service_parts: tuple[MediaService, FakeDownloader, FakeProcessor, FakeStorage, FakeRegistry],
) -> None:
    service, downloader, processor, _storage, _registry = service_parts
    formats = (
        MediaFormat(
            "22",
            "mp4",
            height=720,
            video_codec="h264",
            audio_codec="aac",
            filesize=1000,
        ),
    )
    plan = FormatPlanner().plan(formats, VideoProfileRequest())

    result = service.generate_video(metadata(), plan, formats=formats)

    assert result.state is MediaResultState.COMPLETED
    assert downloader.video_downloads == ["abcdefghijk"]
    assert processor.requests == []
    assert processor.preflights == [(False, True)]


def test_generate_mp3_downloads_audio_only_and_thumbnail_on_demand(
    service_parts: tuple[MediaService, FakeDownloader, FakeProcessor, FakeStorage, FakeRegistry],
) -> None:
    service, downloader, processor, _storage, _registry = service_parts

    result = service.generate_mp3(metadata(), MP3Profile(), formats=FORMATS)

    assert result.state is MediaResultState.COMPLETED
    assert downloader.video_downloads == []
    assert downloader.audio_downloads == ["140"]
    assert downloader.thumbnail_downloads == ["abcdefghijk"]
    assert processor.requests[0].thumbnail_path is not None


def test_generate_mp3_with_cover_disabled_never_downloads_thumbnail(
    service_parts: tuple[MediaService, FakeDownloader, FakeProcessor, FakeStorage, FakeRegistry],
) -> None:
    service, downloader, _processor, _storage, _registry = service_parts

    service.generate_mp3(metadata(), MP3Profile(embed_thumbnail=False), formats=FORMATS)

    assert downloader.thumbnail_downloads == []


def test_duplicate_mp3_does_not_require_best_effort_thumbnail_to_still_exist(
    service_parts: tuple[MediaService, FakeDownloader, FakeProcessor, FakeStorage, FakeRegistry],
) -> None:
    service, downloader, processor, storage, registry = service_parts
    now = datetime.now(UTC)
    key = MediaArtifactKey(
        "abcdefghijk",
        MediaArtifactType.AUDIO,
        "mp3:192",
        "mp3",
        audio_codec="mp3",
        audio_bitrate_kbps=192,
    )
    registry.existing = MediaArtifactRecord(
        "artifact",
        key,
        "completed",
        "valid",
        "Audio/existing.mp3",
        8,
        None,
        now,
        now,
    )
    storage.inspection = MediaIntegrityState.DUPLICATE

    result = service.generate_mp3(metadata(), MP3Profile(), formats=FORMATS)

    assert result.state is MediaResultState.DUPLICATE
    assert downloader.audio_downloads == []
    assert processor.expectations[-1].expect_thumbnail is False


def test_cancel_fans_out_to_external_processes_and_staging(
    service_parts: tuple[MediaService, FakeDownloader, FakeProcessor, FakeStorage, FakeRegistry],
) -> None:
    service, downloader, processor, storage, _registry = service_parts

    service.cancel()

    assert downloader.cancelled == 1
    assert processor.cancelled == 1
    assert storage.cleaned == 1


def test_batch_isolates_unavailable_quality_and_continues_later_item(
    service_parts: tuple[MediaService, FakeDownloader, FakeProcessor, FakeStorage, FakeRegistry],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, downloader, _processor, _storage, _registry = service_parts

    def discover(video_id: str) -> tuple[MediaFormat, ...]:
        if video_id == "bbbbbbbbbbb":
            return (MediaFormat("18", "mp4", height=720, video_codec="h264", audio_codec="aac"),)
        return FORMATS

    monkeypatch.setattr(downloader, "discover_formats", discover)
    requests = (
        MediaBatchRequest(metadata("aaaaaaaaaaa"), VideoProfileRequest()),
        MediaBatchRequest(
            metadata("bbbbbbbbbbb"),
            VideoProfileRequest(profile=VideoProfile.RESOLUTION, target_height=1080),
        ),
        MediaBatchRequest(metadata("ccccccccccc"), mp3_profile=MP3Profile()),
    )

    results = service.generate_batch(requests)

    assert [result.state for result in results] == [
        MediaResultState.COMPLETED,
        MediaResultState.FAILED,
        MediaResultState.COMPLETED,
    ]


def test_batch_cancel_stops_before_next_item(
    service_parts: tuple[MediaService, FakeDownloader, FakeProcessor, FakeStorage, FakeRegistry],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    service, _downloader, _processor, _storage, _registry = service_parts
    original = service.generate_mp3

    def cancel_after_first(*args: object, **kwargs: object) -> MediaResult:
        result = original(*args, **kwargs)  # type: ignore[arg-type]
        service.cancel()
        return result

    monkeypatch.setattr(service, "generate_mp3", cancel_after_first)
    requests = tuple(
        MediaBatchRequest(metadata(video_id), mp3_profile=MP3Profile())
        for video_id in ("aaaaaaaaaaa", "bbbbbbbbbbb")
    )

    results = service.generate_batch(requests)

    assert len(results) == 1

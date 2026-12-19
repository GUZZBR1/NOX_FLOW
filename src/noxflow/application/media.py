"""M5 orchestration for verified video and MP3 artifacts."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
from functools import partial
from pathlib import Path

from noxflow.application.format_planner import FormatPlanner
from noxflow.domain.media import (
    MediaError,
    MediaErrorCode,
    MediaFormat,
    MediaMetadata,
    MP3Profile,
    VideoOutputPlan,
    VideoProfileRequest,
)
from noxflow.ports.media_download import DownloadProgress, MediaDownloadPort
from noxflow.ports.media_processing import (
    MediaExpectation,
    MediaKind,
    MediaProcessingRequest,
    MediaProcessor,
    ThumbnailFailurePolicy,
)
from noxflow.ports.media_storage import (
    MediaArtifactKey,
    MediaArtifactRegistry,
    MediaArtifactType,
    MediaDestination,
    MediaIntegrityState,
    MediaPublicationState,
    MediaSpaceEstimate,
    MediaStorage,
)


class MediaResultState(StrEnum):
    COMPLETED = "completed"
    DUPLICATE = "duplicate"
    CANCELLED = "cancelled"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class MediaResult:
    metadata: MediaMetadata
    artifact_type: MediaArtifactType
    state: MediaResultState
    relative_path: Path | None = None
    warnings: tuple[str, ...] = ()
    error: MediaError | None = None


@dataclass(frozen=True, slots=True)
class MediaBatchRequest:
    metadata: MediaMetadata
    video_request: VideoProfileRequest | None = None
    mp3_profile: MP3Profile | None = None


class MediaService:
    """Coordinate discovery, download, processing, verification and publication."""

    def __init__(
        self,
        downloader: MediaDownloadPort,
        processor: MediaProcessor,
        storage: MediaStorage,
        registry: MediaArtifactRegistry,
        planner: FormatPlanner | None = None,
    ) -> None:
        self._downloader = downloader
        self._processor = processor
        self._storage = storage
        self._registry = registry
        self._planner = planner or FormatPlanner()
        self._cancelled = threading.Event()

    def prepare(self) -> None:
        self._downloader.prepare()
        self._processor.reset()
        self._cancelled.clear()

    def cancel(self) -> None:
        self._cancelled.set()
        self._downloader.cancel()
        self._processor.cancel()
        self._storage.cleanup()

    def discover_formats(self, video_id: str) -> tuple[MediaFormat, ...]:
        return self._downloader.discover_formats(video_id)

    def plan_video(
        self, formats: Iterable[MediaFormat], request: VideoProfileRequest
    ) -> VideoOutputPlan:
        return self._planner.plan(formats, request)

    def available_heights(self, formats: Iterable[MediaFormat]) -> tuple[int, ...]:
        return self._planner.available_heights(formats)

    def generate_video(
        self,
        metadata: MediaMetadata,
        plan: VideoOutputPlan,
        *,
        formats: Iterable[MediaFormat] | None = None,
        transcode_confirmed: bool = False,
        is_cancelled: Callable[[], bool] | None = None,
        on_progress: Callable[[DownloadProgress], None] | None = None,
    ) -> MediaResult:
        cancelled = self._cancellation_check(is_cancelled)
        if plan.needs_video_transcode and not transcode_confirmed:
            raise MediaError(
                MediaErrorCode.TRANSCODE_REQUIRED,
                "Este plano exige recodificação de vídeo e precisa de confirmação explícita.",
            )
        known = tuple(formats or self.discover_formats(metadata.video_id))
        selected = {item.format_id: item for item in known}
        video_format = selected.get(plan.video_format_id)
        audio_format = selected.get(plan.audio_format_id) if plan.audio_format_id else None
        if video_format is None or (plan.audio_format_id is not None and audio_format is None):
            raise MediaError(
                MediaErrorCode.FORMAT_UNAVAILABLE,
                "O formato planejado não está mais disponível.",
            )
        key = _video_key(metadata.video_id, plan, video_format, audio_format)
        expectation = MediaExpectation(
            MediaKind.VIDEO,
            plan.output_container,
            expected_duration_seconds=metadata.duration_seconds,
            require_audio=True,
            expected_video_codec=(
                "h264" if plan.needs_video_transcode else video_format.video_codec
            ),
            expected_audio_codec=(
                "aac"
                if plan.needs_video_transcode or plan.needs_audio_transcode
                else (audio_format.audio_codec if audio_format else video_format.audio_codec)
            ),
        )
        duplicate = self._duplicate(metadata, key, expectation)
        if duplicate is not None:
            return duplicate
        estimate = _video_space_estimate(plan)
        self._processor.preflight(
            require_ffmpeg=(
                plan.needs_merge
                or plan.needs_remux
                or plan.needs_video_transcode
                or plan.needs_audio_transcode
            ),
            require_ffprobe=True,
        )
        self._storage.require_space(estimate)
        staging = self._storage.create_staging(key)
        try:
            download_guard = self._space_guard(cancelled, estimate.margin_bytes)
            streams = self._downloader.download_video_streams(
                metadata.video_id,
                plan,
                staging.directory,
                is_cancelled=download_guard,
                on_progress=on_progress,
            )
            self._storage.checkpoint_space(estimate.margin_bytes)
            if cancelled():
                return MediaResult(metadata, MediaArtifactType.VIDEO, MediaResultState.CANCELLED)
            processing_warnings: tuple[str, ...] = ()
            processed_path = streams.video_path
            if (
                plan.needs_merge
                or plan.needs_remux
                or plan.needs_video_transcode
                or plan.needs_audio_transcode
            ):
                output = staging.directory / f"verified.{plan.output_container}"
                processing = self._processor.process(
                    MediaProcessingRequest(
                        input_path=streams.video_path,
                        audio_input_path=streams.audio_path,
                        output_path=output,
                        video_plan=plan,
                    )
                )
                processed_path = processing.path
                processing_warnings = processing.warnings
            inspection = self._processor.verify(processed_path, expectation)
            if not inspection.valid:
                raise MediaError(
                    MediaErrorCode.MEDIA_INVALID,
                    "O vídeo final não passou pela verificação de integridade.",
                    technical_detail=";".join(inspection.failures),
                )
            publication = self._storage.publish(
                staging,
                processed_path,
                key,
                _destination(metadata),
                verifier=lambda path: self._processor.verify(path, expectation).valid,
                is_cancelled=cancelled,
            )
            if publication.state is MediaPublicationState.CANCELLED:
                return MediaResult(metadata, MediaArtifactType.VIDEO, MediaResultState.CANCELLED)
            if publication.relative_path is None or publication.size_bytes is None:
                raise MediaError(
                    MediaErrorCode.DESTINATION_UNAVAILABLE,
                    "O vídeo não pôde ser publicado.",
                )
            self._registry.register_media_artifact(
                key,
                relative_path=publication.relative_path.as_posix(),
                size_bytes=publication.size_bytes,
            )
            return MediaResult(
                metadata,
                MediaArtifactType.VIDEO,
                MediaResultState.COMPLETED,
                publication.relative_path,
                tuple((*plan.warnings, *processing_warnings, *inspection.warnings)),
            )
        finally:
            self._storage.cleanup(staging)

    def generate_mp3(
        self,
        metadata: MediaMetadata,
        profile: MP3Profile,
        *,
        formats: Iterable[MediaFormat] | None = None,
        is_cancelled: Callable[[], bool] | None = None,
        on_progress: Callable[[DownloadProgress], None] | None = None,
    ) -> MediaResult:
        cancelled = self._cancellation_check(is_cancelled)
        key = _mp3_key(metadata.video_id, profile)
        expectation = MediaExpectation(
            MediaKind.MP3,
            "mp3",
            expected_duration_seconds=metadata.duration_seconds,
            mp3_bitrate=profile.bitrate,
            metadata=metadata if profile.embed_metadata else None,
            # Cover embedding is best-effort. An otherwise valid MP3 without a
            # cover remains a usable duplicate of the requested bitrate.
            expect_thumbnail=False,
        )
        # Check the registry before asking yt-dlp for formats: a song already
        # verified at this bitrate must not cost a metadata call.
        duplicate = self._duplicate(metadata, key, expectation)
        if duplicate is not None:
            return duplicate
        known = tuple(formats or self.discover_formats(metadata.video_id))
        audio = self._planner.best_audio(known)
        estimated_source = audio.effective_size_bytes or 0
        estimated_output = (
            int((metadata.duration_seconds or 0) * int(profile.bitrate) * 125)
            if metadata.duration_seconds
            else estimated_source
        )
        estimate = MediaSpaceEstimate(
            estimated_source,
            estimated_output,
            estimated_output,
            exact=False,
        )
        self._processor.preflight(require_ffmpeg=True, require_ffprobe=True)
        self._storage.require_space(estimate)
        staging = self._storage.create_staging(key)
        warnings: list[str] = []
        try:
            download_guard = self._space_guard(cancelled, estimate.margin_bytes)
            source = self._downloader.download_audio_stream(
                metadata.video_id,
                audio.format_id,
                staging.directory,
                is_cancelled=download_guard,
                on_progress=on_progress,
            )
            thumbnail: Path | None = None
            if profile.embed_thumbnail:
                try:
                    thumbnail = self._downloader.download_thumbnail(
                        metadata.video_id,
                        staging.directory,
                        is_cancelled=cancelled,
                    )
                except MediaError as error:
                    if error.code is MediaErrorCode.CANCELLED:
                        raise
                    warnings.append(
                        "O MP3 foi criado sem miniatura porque a capa não pôde ser obtida."
                    )
            self._storage.checkpoint_space(estimate.margin_bytes)
            output = staging.directory / "verified.mp3"
            processing = self._processor.process(
                MediaProcessingRequest(
                    input_path=source,
                    output_path=output,
                    mp3_profile=profile,
                    metadata=metadata,
                    thumbnail_path=thumbnail,
                    thumbnail_failure_policy=ThumbnailFailurePolicy.WARN,
                )
            )
            expectation = MediaExpectation(
                MediaKind.MP3,
                "mp3",
                expected_duration_seconds=metadata.duration_seconds,
                mp3_bitrate=profile.bitrate,
                metadata=metadata if profile.embed_metadata else None,
                expect_thumbnail=processing.thumbnail_embedded,
            )
            inspection = self._processor.verify(processing.path, expectation)
            if not inspection.valid:
                raise MediaError(
                    MediaErrorCode.MEDIA_INVALID,
                    "O MP3 final não passou pela verificação de integridade.",
                    technical_detail=";".join(inspection.failures),
                )
            publication = self._storage.publish(
                staging,
                processing.path,
                key,
                _destination(metadata),
                verifier=lambda path: self._processor.verify(path, expectation).valid,
                is_cancelled=cancelled,
            )
            if publication.state is MediaPublicationState.CANCELLED:
                return MediaResult(metadata, MediaArtifactType.AUDIO, MediaResultState.CANCELLED)
            if publication.relative_path is None or publication.size_bytes is None:
                raise MediaError(
                    MediaErrorCode.DESTINATION_UNAVAILABLE,
                    "O MP3 não pôde ser publicado.",
                )
            self._registry.register_media_artifact(
                key,
                relative_path=publication.relative_path.as_posix(),
                size_bytes=publication.size_bytes,
            )
            return MediaResult(
                metadata,
                MediaArtifactType.AUDIO,
                MediaResultState.COMPLETED,
                publication.relative_path,
                tuple((*warnings, *processing.warnings, *inspection.warnings)),
            )
        finally:
            self._storage.cleanup(staging)

    def generate_batch(
        self,
        requests: Iterable[MediaBatchRequest],
        *,
        on_result: Callable[[MediaResult, int, int], None] | None = None,
    ) -> tuple[MediaResult, ...]:
        planned = tuple(requests)
        results: list[MediaResult] = []
        for request in planned:
            if self._cancelled.is_set():
                break
            formats: tuple[MediaFormat, ...] = ()
            operations: list[tuple[MediaArtifactType, Callable[[], MediaResult]]] = []
            try:
                formats = self.discover_formats(request.metadata.video_id)
                if request.video_request is not None:
                    plan = self.plan_video(formats, request.video_request)
                    operations.append(
                        (
                            MediaArtifactType.VIDEO,
                            partial(
                                self.generate_video,
                                request.metadata,
                                plan,
                                formats=formats,
                                transcode_confirmed=not plan.needs_video_transcode,
                            ),
                        )
                    )
                if request.mp3_profile is not None:
                    operations.append(
                        (
                            MediaArtifactType.AUDIO,
                            partial(
                                self.generate_mp3,
                                request.metadata,
                                request.mp3_profile,
                                formats=formats,
                            ),
                        )
                    )
                for artifact_type, operation in operations:
                    try:
                        result = operation()
                    except MediaError as error:
                        result = MediaResult(
                            request.metadata,
                            artifact_type,
                            MediaResultState.FAILED,
                            error=error,
                        )
                    results.append(result)
                    if on_result is not None:
                        on_result(result, len(results), len(planned))
            except MediaError as error:
                artifact_type = (
                    MediaArtifactType.VIDEO
                    if request.video_request is not None
                    else MediaArtifactType.AUDIO
                )
                result = MediaResult(
                    request.metadata,
                    artifact_type,
                    MediaResultState.FAILED,
                    error=error,
                )
                results.append(result)
                if on_result is not None:
                    on_result(result, len(results), len(planned))
        return tuple(results)

    def _duplicate(
        self,
        metadata: MediaMetadata,
        key: MediaArtifactKey,
        expectation: MediaExpectation,
    ) -> MediaResult | None:
        existing = self._registry.find_media_artifact(key)
        if not (
            existing is not None
            and existing.status == "completed"
            and existing.relative_path
            and existing.size_bytes is not None
        ):
            return None
        inspection = self._storage.inspect(
            Path(existing.relative_path),
            expected_size=existing.size_bytes,
            verifier=lambda path: self._processor.verify(path, expectation).valid,
        )
        if inspection.state is MediaIntegrityState.DUPLICATE:
            return MediaResult(
                metadata,
                key.artifact_type,
                MediaResultState.DUPLICATE,
                inspection.relative_path,
            )
        if inspection.state is MediaIntegrityState.INVALID:
            self._registry.mark_media_artifact_invalid(key)
        else:
            self._registry.mark_media_artifact_missing(key)
        return None

    def _cancellation_check(self, external: Callable[[], bool] | None) -> Callable[[], bool]:
        return lambda: self._cancelled.is_set() or bool(external and external())

    def _space_guard(
        self,
        cancelled: Callable[[], bool],
        minimum_free_bytes: int,
    ) -> Callable[[], bool]:
        next_check = 0.0

        def check() -> bool:
            nonlocal next_check
            if cancelled():
                return True
            now = time.monotonic()
            if now >= next_check:
                self._storage.checkpoint_space(minimum_free_bytes)
                next_check = now + 2.0
            return False

        return check


def _video_key(
    video_id: str,
    plan: VideoOutputPlan,
    video: MediaFormat,
    audio: MediaFormat | None,
) -> MediaArtifactKey:
    return MediaArtifactKey(
        video_external_id=video_id,
        artifact_type=MediaArtifactType.VIDEO,
        profile_key=(
            f"resolution:{plan.target_height}"
            if plan.profile.value == "resolution"
            else plan.profile.value
        ),
        target_container=plan.output_container,
        target_height=plan.target_height,
        target_fps=video.fps,
        video_codec=video.video_codec,
        audio_codec=(
            "aac"
            if plan.needs_audio_transcode
            else (audio.audio_codec if audio else video.audio_codec)
        ),
        format_selector=plan.format_selector,
    )


def _mp3_key(video_id: str, profile: MP3Profile) -> MediaArtifactKey:
    return MediaArtifactKey(
        video_external_id=video_id,
        artifact_type=MediaArtifactType.AUDIO,
        profile_key=f"mp3:{int(profile.bitrate)}",
        target_container="mp3",
        audio_codec="mp3",
        audio_bitrate_kbps=int(profile.bitrate),
    )


def _video_space_estimate(plan: VideoOutputPlan) -> MediaSpaceEstimate:
    size = plan.estimated_size_bytes or 0
    processing = size if plan.needs_merge or plan.needs_remux or plan.needs_audio_transcode else 0
    if plan.needs_video_transcode:
        processing += size
    return MediaSpaceEstimate(size, size, processing, exact=plan.estimated_size_is_exact)


def _destination(metadata: MediaMetadata) -> MediaDestination:
    return MediaDestination(
        metadata.title,
        metadata.video_id,
        metadata.channel,
        metadata.upload_date,
    )

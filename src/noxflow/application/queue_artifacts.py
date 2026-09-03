"""Execute persisted M6 artifact plans through fresh M4/M5 service instances."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import date
from pathlib import Path
from typing import Any, cast

from noxflow.application.media import MediaResultState, MediaService
from noxflow.application.queue_execution import ExecutionContext, TaskExecutionOutcome
from noxflow.application.transcripts import (
    BatchLanguageMode,
    BatchTranscriptPolicy,
    TranscriptResult,
    TranscriptResultState,
    TranscriptService,
)
from noxflow.domain.media import (
    MediaError,
    MediaErrorCode,
    MediaFormat,
    MediaMetadata,
    MP3Bitrate,
    MP3Profile,
    VideoOutputPlan,
    VideoProfile,
    VideoProfileRequest,
)
from noxflow.domain.queue import ArtifactTask
from noxflow.domain.transcript import (
    SubtitleTrack,
    TrackType,
    TranscriptError,
    TranscriptErrorCode,
    TranscriptFormat,
)
from noxflow.ports.media_download import DownloadProgress


class ArtifactQueueExecutor:
    """Thread-safe bridge: mutable adapters are scoped to one attempt."""

    def __init__(
        self,
        media_factory: Callable[[], MediaService],
        transcript_factory: Callable[[], TranscriptService],
    ) -> None:
        self._media_factory = media_factory
        self._transcript_factory = transcript_factory

    def execute(self, task: ArtifactTask, context: ExecutionContext) -> TaskExecutionOutcome:
        try:
            payload = dict(task.plan.payload())
            if task.artifact_kind.value == "video":
                return self._video(payload, context)
            if task.artifact_kind.value == "audio":
                return self._audio(payload, context)
            return self._transcript(payload, context)
        except MediaError as error:
            if error.code is MediaErrorCode.CANCELLED:
                return TaskExecutionOutcome.cancelled(error.user_message)
            return TaskExecutionOutcome.failed(
                error.code.value,
                error.user_message,
                technical_detail=error.technical_detail,
            )
        except TranscriptError as error:
            if error.code is TranscriptErrorCode.CANCELLED:
                return TaskExecutionOutcome.cancelled(error.user_message)
            return TaskExecutionOutcome.failed(
                error.code.value,
                error.user_message,
                technical_detail=error.technical_detail,
            )
        except (KeyError, TypeError, ValueError) as error:
            return TaskExecutionOutcome.failed(
                "invalid_plan",
                "O plano persistido desta subtarefa é inválido.",
                technical_detail=type(error).__name__,
            )

    def _media_service(self, context: ExecutionContext) -> MediaService:
        service = self._media_factory()
        context.on_cancel(service.cancel)
        service.prepare()
        return service

    def _video(self, payload: Mapping[str, Any], context: ExecutionContext) -> TaskExecutionOutcome:
        metadata = _metadata(payload)
        service = self._media_service(context)
        formats = _media_formats(payload.get("formats"))
        if not formats:
            formats = service.discover_formats(metadata.video_id)
        if "plan" in payload:
            plan = _video_plan(_mapping(payload, "plan"))
        else:
            plan = service.plan_video(formats, _video_request(_mapping(payload, "request")))
        result = service.generate_video(
            metadata,
            plan,
            formats=formats,
            transcode_confirmed=bool(payload.get("transcode_confirmed", False)),
            is_cancelled=context.is_cancelled,
            on_progress=_progress_callback(context),
        )
        return _media_outcome(result.state, result.relative_path)

    def _audio(self, payload: Mapping[str, Any], context: ExecutionContext) -> TaskExecutionOutcome:
        metadata = _metadata(payload)
        service = self._media_service(context)
        result = service.generate_mp3(
            metadata,
            _mp3_profile(_mapping(payload, "profile")),
            is_cancelled=context.is_cancelled,
            on_progress=_progress_callback(context),
        )
        return _media_outcome(result.state, result.relative_path)

    def _transcript(
        self, payload: Mapping[str, Any], context: ExecutionContext
    ) -> TaskExecutionOutcome:
        service = self._transcript_factory()
        context.on_cancel(service.cancel)
        service.prepare()
        title = _text(payload, "title")
        video_id = _text(payload, "video_id")
        if "track" in payload:
            track = _subtitle_track(video_id, _mapping(payload, "track"))
            result = service.generate(
                track,
                title,
                TranscriptFormat(_text(payload, "format")),
                is_cancelled=context.is_cancelled,
            )
        else:
            policy = _transcript_policy(_mapping(payload, "policy"))
            results = service.generate_batch(
                ((video_id, title),),
                policy,
                is_cancelled=context.is_cancelled,
            )
            if not results:
                return TaskExecutionOutcome.cancelled()
            if policy.language_mode is BatchLanguageMode.ALL:
                return _all_transcripts_outcome(results)
            result = results[0]
        if result.state is TranscriptResultState.COMPLETED:
            return TaskExecutionOutcome.completed(_path_text(result.relative_path))
        if result.state is TranscriptResultState.DUPLICATE:
            return TaskExecutionOutcome.duplicate(_path_text(result.relative_path))
        if result.state is TranscriptResultState.CANCELLED:
            return TaskExecutionOutcome.cancelled()
        error = result.error
        return TaskExecutionOutcome.failed(
            error.code.value if error is not None else result.state.value,
            error.user_message if error is not None else "A transcrição não pôde ser gerada.",
            technical_detail=error.technical_detail if error is not None else None,
        )


def _all_transcripts_outcome(
    results: tuple[TranscriptResult, ...],
) -> TaskExecutionOutcome:
    cancelled = next(
        (result for result in results if result.state is TranscriptResultState.CANCELLED), None
    )
    if cancelled is not None:
        return TaskExecutionOutcome.cancelled()
    failed = next(
        (
            result
            for result in results
            if result.state in {TranscriptResultState.FAILED, TranscriptResultState.NO_SUBTITLES}
        ),
        None,
    )
    if failed is not None:
        error = failed.error
        return TaskExecutionOutcome.failed(
            error.code.value if error is not None else failed.state.value,
            error.user_message
            if error is not None
            else "Uma ou mais legendas não puderam ser geradas.",
            technical_detail=error.technical_detail if error is not None else None,
        )
    if all(result.state is TranscriptResultState.DUPLICATE for result in results):
        return TaskExecutionOutcome.duplicate()
    return TaskExecutionOutcome.completed()


def _progress_callback(context: ExecutionContext) -> Callable[[DownloadProgress], None]:
    def report(progress: DownloadProgress) -> None:
        context.progress(
            completed_bytes=progress.downloaded_bytes,
            total_bytes=progress.total_bytes,
            speed_bytes_per_second=progress.speed_bytes_per_second,
            eta_seconds=progress.eta_seconds,
        )

    return report


def _media_outcome(state: MediaResultState, path: Path | None) -> TaskExecutionOutcome:
    if state is MediaResultState.COMPLETED:
        return TaskExecutionOutcome.completed(_path_text(path))
    if state is MediaResultState.DUPLICATE:
        return TaskExecutionOutcome.duplicate(_path_text(path))
    if state is MediaResultState.CANCELLED:
        return TaskExecutionOutcome.cancelled()
    return TaskExecutionOutcome.failed("media_failed", "O artefato de mídia falhou.")


def _metadata(payload: Mapping[str, Any]) -> MediaMetadata:
    raw = _mapping(payload, "metadata")
    upload = raw.get("upload_date")
    return MediaMetadata(
        video_id=_text(raw, "video_id"),
        title=_text(raw, "title"),
        channel=_optional_text(raw.get("channel")),
        upload_date=date.fromisoformat(upload) if isinstance(upload, str) else None,
        source_url=_optional_text(raw.get("source_url")),
        duration_seconds=_optional_float(raw.get("duration_seconds")),
        thumbnail_url=_optional_text(raw.get("thumbnail_url")),
    )


def _video_plan(raw: Mapping[str, Any]) -> VideoOutputPlan:
    warnings = raw.get("warnings", ())
    if not isinstance(warnings, list) or not all(isinstance(item, str) for item in warnings):
        raise TypeError("invalid video warnings")
    return VideoOutputPlan(
        profile=VideoProfile(_text(raw, "profile")),
        target_height=_integer(raw, "target_height"),
        video_format_id=_text(raw, "video_format_id"),
        audio_format_id=_optional_text(raw.get("audio_format_id")),
        output_container=_text(raw, "output_container"),
        needs_merge=_boolean(raw, "needs_merge"),
        needs_remux=_boolean(raw, "needs_remux"),
        needs_video_transcode=_boolean(raw, "needs_video_transcode"),
        estimated_size_bytes=_optional_integer(raw.get("estimated_size_bytes")),
        estimated_size_is_exact=_boolean(raw, "estimated_size_is_exact"),
        warnings=tuple(warnings),
        needs_audio_transcode=bool(raw.get("needs_audio_transcode", False)),
    )


def _video_request(raw: Mapping[str, Any]) -> VideoProfileRequest:
    return VideoProfileRequest(
        VideoProfile(_text(raw, "profile")),
        _optional_integer(raw.get("target_height")),
    )


def _media_formats(value: object) -> tuple[MediaFormat, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise TypeError("formats must be a list")
    results = []
    for item in value:
        if not isinstance(item, dict):
            raise TypeError("format must be an object")
        raw = cast(dict[str, Any], item)
        results.append(
            MediaFormat(
                format_id=_text(raw, "format_id"),
                ext=_text(raw, "ext"),
                width=_optional_integer(raw.get("width")),
                height=_optional_integer(raw.get("height")),
                fps=_optional_float(raw.get("fps")),
                video_codec=_optional_text(raw.get("video_codec")),
                audio_codec=_optional_text(raw.get("audio_codec")),
                dynamic_range=_optional_text(raw.get("dynamic_range")),
                filesize=_optional_integer(raw.get("filesize")),
                filesize_approx=_optional_integer(raw.get("filesize_approx")),
                video_bitrate_kbps=_optional_float(raw.get("video_bitrate_kbps")),
                audio_bitrate_kbps=_optional_float(raw.get("audio_bitrate_kbps")),
            )
        )
    return tuple(results)


def _mp3_profile(raw: Mapping[str, Any]) -> MP3Profile:
    return MP3Profile(
        MP3Bitrate(_integer(raw, "bitrate")),
        _boolean(raw, "embed_metadata"),
        _boolean(raw, "embed_thumbnail"),
    )


def _subtitle_track(video_id: str, raw: Mapping[str, Any]) -> SubtitleTrack:
    return SubtitleTrack(
        video_id=video_id,
        language_code=_text(raw, "language_code"),
        language_name=_text(raw, "language_name"),
        track_type=TrackType(_text(raw, "track_type")),
        source_format=_text(raw, "source_format"),
        source_reference=_text(raw, "source_reference"),
    )


def _transcript_policy(raw: Mapping[str, Any]) -> BatchTranscriptPolicy:
    raw_mode = raw.get("language_mode", BatchLanguageMode.PREFERRED.value)
    if not isinstance(raw_mode, str):
        raise TypeError("language_mode must be text")
    return BatchTranscriptPolicy(
        format=TranscriptFormat(_text(raw, "format")),
        language_code=_optional_text(raw.get("language_code")),
        preferred_track_type=TrackType(_text(raw, "preferred_track_type")),
        allow_same_language_type_fallback=_boolean(raw, "allow_same_language_type_fallback"),
        language_mode=BatchLanguageMode(raw_mode),
    )


def _mapping(raw: Mapping[str, Any], key: str) -> Mapping[str, Any]:
    value = raw[key]
    if not isinstance(value, dict):
        raise TypeError(f"{key} must be an object")
    return cast(dict[str, Any], value)


def _text(raw: Mapping[str, Any], key: str) -> str:
    value = raw[key]
    if not isinstance(value, str) or not value.strip():
        raise TypeError(f"{key} must be text")
    return value


def _optional_text(value: object) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str):
        raise TypeError("optional text has invalid type")
    return value


def _integer(raw: Mapping[str, Any], key: str) -> int:
    value = raw[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{key} must be an integer")
    return value


def _optional_integer(value: object) -> int | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError("optional integer has invalid type")
    return value


def _optional_float(value: object) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError("optional number has invalid type")
    return float(value)


def _boolean(raw: Mapping[str, Any], key: str) -> bool:
    value = raw[key]
    if not isinstance(value, bool):
        raise TypeError(f"{key} must be a boolean")
    return value


def _path_text(path: Path | None) -> str | None:
    return None if path is None else path.as_posix()

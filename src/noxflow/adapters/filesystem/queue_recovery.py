"""Integrity-backed reconciliation and narrowly scoped staging cleanup for M6."""

from __future__ import annotations

import shutil
from functools import partial
from pathlib import Path

from noxflow.adapters.database.gateway import SqliteDatabaseGateway
from noxflow.adapters.filesystem.media_storage import FilesystemMediaStorage
from noxflow.adapters.filesystem.transcript_storage import FilesystemTranscriptStorage
from noxflow.adapters.media.ffmpeg import FFmpegMediaProcessor
from noxflow.application.queue_artifacts import (
    _mapping,
    _media_formats,
    _metadata,
    _mp3_profile,
    _subtitle_track,
    _text,
    _video_plan,
)
from noxflow.application.queue_recovery import RecoveryInspection
from noxflow.application.transcript_conversion import validate_transcript_content
from noxflow.config.models import AppPaths
from noxflow.domain.media import MediaError
from noxflow.domain.queue import ArtifactKind, ArtifactTask
from noxflow.domain.transcript import TRANSCRIPT_SCHEMA_VERSION, TranscriptFormat
from noxflow.ports.media_processing import MediaExpectation, MediaKind
from noxflow.ports.media_storage import (
    MediaArtifactKey,
    MediaArtifactType,
    MediaIntegrityState,
)
from noxflow.ports.queue import ArtifactTaskRecord
from noxflow.ports.transcript_registry import TranscriptArtifactKey
from noxflow.ports.transcript_storage import ArtifactIntegrityState


class FilesystemQueueRecovery:
    """Recognize already-published finals; never treats partial files as success."""

    def __init__(self, paths: AppPaths, database: SqliteDatabaseGateway) -> None:
        self._paths = paths
        self._database = database
        self._media_storage = FilesystemMediaStorage(paths)
        self._transcript_storage = FilesystemTranscriptStorage(paths)

    def prepare_recovery(self) -> None:
        """Discard only NoxFlow staging after the prior process is known dead."""
        root = self._paths.results / ".partial"
        for name in ("Media", "Transcricoes"):
            target = root / name
            if not target.exists() or target.is_symlink():
                continue
            try:
                resolved_root = root.resolve(strict=True)
                resolved = target.resolve(strict=True)
            except OSError:
                continue
            if resolved.is_relative_to(resolved_root) and resolved.is_dir():
                shutil.rmtree(resolved)

    def inspect(self, task: ArtifactTask) -> RecoveryInspection:
        try:
            if task.artifact_kind is ArtifactKind.TRANSCRIPT:
                return self._transcript(task)
            return self._media(task)
        except (KeyError, MediaError, OSError, TypeError, ValueError):
            return RecoveryInspection(detail="O plano persistido não pôde ser reconciliado.")

    def discard_staging(self, record: ArtifactTaskRecord) -> None:
        raw = record.staging_path
        if raw is None:
            return
        candidate = Path(raw)
        if candidate.is_absolute() or ".." in candidate.parts:
            return
        root = self._paths.results / ".partial"
        target = self._paths.results / candidate
        try:
            resolved_root = root.resolve(strict=True)
            resolved = target.resolve(strict=True)
        except OSError:
            return
        if target.is_symlink() or not resolved.is_relative_to(resolved_root):
            return
        if resolved.is_dir():
            shutil.rmtree(resolved)
        elif resolved.is_file():
            resolved.unlink()

    def _transcript(self, task: ArtifactTask) -> RecoveryInspection:
        payload = dict(task.plan.payload())
        track_raw = payload.get("track")
        if not isinstance(track_raw, dict):
            return RecoveryInspection(
                detail="Esta seleção por política deve ser reiniciada em staging limpo."
            )
        video_id = _text(payload, "video_id")
        track = _subtitle_track(video_id, track_raw)
        output_format = TranscriptFormat(_text(payload, "format"))
        key = TranscriptArtifactKey(
            video_id,
            "transcript",
            track.language_code,
            track.track_type.value,
            output_format.value,
            TRANSCRIPT_SCHEMA_VERSION,
        )
        artifact = self._database.find_transcript_artifact(key)
        if (
            artifact is None
            or artifact.status != "completed"
            or artifact.relative_path is None
            or artifact.size_bytes is None
        ):
            return RecoveryInspection(detail="Nenhum arquivo final registrado; reinício seguro.")
        inspection = self._transcript_storage.inspect(
            Path(artifact.relative_path),
            expected_size=artifact.size_bytes,
            validator=partial(validate_transcript_content, format=output_format),
        )
        if inspection.state is ArtifactIntegrityState.DUPLICATE:
            return RecoveryInspection(
                True, inspection.relative_path, detail="Final íntegro recuperado."
            )
        return RecoveryInspection(detail="O final registrado não é íntegro; reinício necessário.")

    def _media(self, task: ArtifactTask) -> RecoveryInspection:
        payload = dict(task.plan.payload())
        metadata = _metadata(payload)
        processor = FFmpegMediaProcessor()
        if task.artifact_kind is ArtifactKind.AUDIO:
            profile = _mp3_profile(_mapping(payload, "profile"))
            key = MediaArtifactKey(
                metadata.video_id,
                MediaArtifactType.AUDIO,
                f"mp3:{int(profile.bitrate)}",
                "mp3",
                audio_codec="mp3",
                audio_bitrate_kbps=int(profile.bitrate),
            )
            expectation = MediaExpectation(
                MediaKind.MP3,
                "mp3",
                expected_duration_seconds=metadata.duration_seconds,
                mp3_bitrate=profile.bitrate,
                metadata=metadata if profile.embed_metadata else None,
            )
        else:
            plan = _video_plan(_mapping(payload, "plan"))
            formats = _media_formats(payload.get("formats"))
            selected = {item.format_id: item for item in formats}
            video = selected.get(plan.video_format_id)
            audio = selected.get(plan.audio_format_id) if plan.audio_format_id else None
            if video is None or (plan.audio_format_id is not None and audio is None):
                return RecoveryInspection(detail="Plano legado sem formatos; reinício necessário.")
            key = MediaArtifactKey(
                metadata.video_id,
                MediaArtifactType.VIDEO,
                f"resolution:{plan.target_height}"
                if plan.profile.value == "resolution"
                else plan.profile.value,
                plan.output_container,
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
            expectation = MediaExpectation(
                MediaKind.VIDEO,
                plan.output_container,
                expected_duration_seconds=metadata.duration_seconds,
                require_audio=True,
                expected_video_codec=("h264" if plan.needs_video_transcode else video.video_codec),
                expected_audio_codec=(
                    "aac"
                    if plan.needs_video_transcode or plan.needs_audio_transcode
                    else (audio.audio_codec if audio else video.audio_codec)
                ),
            )
        artifact = self._database.find_media_artifact(key)
        if (
            artifact is None
            or artifact.status != "completed"
            or artifact.relative_path is None
            or artifact.size_bytes is None
        ):
            return RecoveryInspection(detail="Nenhum arquivo final registrado; reinício seguro.")
        inspection = self._media_storage.inspect(
            Path(artifact.relative_path),
            expected_size=artifact.size_bytes,
            verifier=lambda path: processor.verify(path, expectation).valid,
        )
        if inspection.state is MediaIntegrityState.DUPLICATE:
            return RecoveryInspection(
                True, inspection.relative_path, detail="Final íntegro recuperado."
            )
        return RecoveryInspection(detail="O final registrado não é íntegro; reinício necessário.")

"""Deterministic selection of concrete media streams from normalized formats."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from math import ceil

from noxflow.domain.media import (
    MediaError,
    MediaErrorCode,
    MediaFormat,
    VideoOutputPlan,
    VideoProfile,
    VideoProfileRequest,
)

_COMPATIBILITY_MAX_HEIGHT = 1080
_MERGE_OVERHEAD = 1.02
_TRANSCODE_HEADROOM = 1.10


@dataclass(frozen=True, slots=True)
class _Candidate:
    video: MediaFormat
    audio: MediaFormat | None


class FormatPlanner:
    """Turn a user profile into one canonical, reproducible output plan."""

    def plan(
        self,
        formats: Iterable[MediaFormat],
        request: VideoProfileRequest,
    ) -> VideoOutputPlan:
        available = _unique_formats(formats)
        videos = tuple(item for item in available if item.has_video and item.height is not None)
        if not videos:
            raise MediaError(
                MediaErrorCode.NO_VIDEO_STREAM,
                "Nenhuma stream de vídeo utilizável está disponível.",
            )
        has_separate_audio = any(item.is_audio_only for item in available)
        usable_videos = tuple(item for item in videos if item.has_audio or has_separate_audio)
        if not usable_videos:
            raise MediaError(
                MediaErrorCode.NO_AUDIO_STREAM,
                "Nenhuma stream de áudio está disponível para os formatos de vídeo.",
            )

        eligible = self._eligible_videos(usable_videos, request)
        video = max(eligible, key=lambda item: self._video_rank(item, request.profile))
        assert video.height is not None
        audio = None if video.has_audio else self._select_audio(available, request.profile)
        if not video.has_audio and audio is None:
            raise MediaError(
                MediaErrorCode.NO_AUDIO_STREAM,
                "Nenhuma stream de áudio está disponível para esta qualidade.",
            )

        candidate = _Candidate(video, audio)
        container, transcode = self._container(candidate, request.profile)
        audio_transcode = request.profile is VideoProfile.COMPATIBILITY_MAX and not _is_aac(
            audio.audio_codec if audio is not None else video.audio_codec
        )
        needs_merge = audio is not None
        needs_remux = container != video.ext
        warnings = self._warnings(candidate, request.profile, transcode)
        size, exact = _estimate_size(
            candidate, needs_merge, needs_remux, transcode, audio_transcode
        )
        return VideoOutputPlan(
            profile=request.profile,
            target_height=video.height,
            video_format_id=video.format_id,
            audio_format_id=audio.format_id if audio is not None else None,
            output_container=container,
            needs_merge=needs_merge,
            needs_remux=needs_remux,
            needs_video_transcode=transcode,
            estimated_size_bytes=size,
            estimated_size_is_exact=exact,
            warnings=warnings,
            needs_audio_transcode=audio_transcode,
        )

    def available_heights(self, formats: Iterable[MediaFormat]) -> tuple[int, ...]:
        """Return only heights backed by at least one real video format."""
        available = tuple(formats)
        has_separate_audio = any(item.is_audio_only for item in available)
        return tuple(
            sorted(
                {
                    item.height
                    for item in available
                    if item.has_video
                    and item.height is not None
                    and (item.has_audio or has_separate_audio)
                },
                reverse=True,
            )
        )

    def best_audio(self, formats: Iterable[MediaFormat]) -> MediaFormat:
        """Select the best real audio source without requiring a video download."""
        audio = self._select_audio(_unique_formats(formats), VideoProfile.BEST_AVAILABLE)
        if audio is None:
            raise MediaError(
                MediaErrorCode.NO_AUDIO_STREAM,
                "Nenhuma stream de áudio utilizável está disponível.",
            )
        return audio

    def _eligible_videos(
        self,
        videos: tuple[MediaFormat, ...],
        request: VideoProfileRequest,
    ) -> tuple[MediaFormat, ...]:
        if request.profile is VideoProfile.RESOLUTION:
            matches = tuple(item for item in videos if item.height == request.target_height)
            if not matches:
                raise MediaError(
                    MediaErrorCode.QUALITY_UNAVAILABLE,
                    f"A resolução {request.target_height}p não está disponível para este vídeo.",
                )
            return matches
        if request.profile is VideoProfile.COMPATIBILITY_MAX:
            capped = tuple(
                item
                for item in videos
                if item.height is not None and item.height <= _COMPATIBILITY_MAX_HEIGHT
            )
            if not capped:
                raise MediaError(
                    MediaErrorCode.FORMAT_UNAVAILABLE,
                    "Não há formato de vídeo disponível até 1080p.",
                )
            return capped
        return videos

    def _video_rank(
        self,
        item: MediaFormat,
        profile: VideoProfile,
    ) -> tuple[int, int, float, int, int, float, str]:
        compatible = int(_is_h264(item.video_codec))
        if profile is not VideoProfile.COMPATIBILITY_MAX:
            compatible = 0
        return (
            compatible,
            item.height or 0,
            item.fps or 0.0,
            int(item.is_hdr),
            _video_codec_rank(item.video_codec),
            item.video_bitrate_kbps or 0.0,
            item.format_id,
        )

    def _select_audio(
        self,
        formats: tuple[MediaFormat, ...],
        profile: VideoProfile,
    ) -> MediaFormat | None:
        audio = tuple(item for item in formats if item.is_audio_only)
        if not audio:
            return None

        def rank(item: MediaFormat) -> tuple[int, float, int, int, str]:
            compatibility = int(_is_aac(item.audio_codec))
            if profile is not VideoProfile.COMPATIBILITY_MAX:
                compatibility = 0
            return (
                compatibility,
                item.audio_bitrate_kbps or 0.0,
                _audio_codec_rank(item.audio_codec),
                item.effective_size_bytes or 0,
                item.format_id,
            )

        return max(audio, key=rank)

    def _container(
        self,
        candidate: _Candidate,
        profile: VideoProfile,
    ) -> tuple[str, bool]:
        video_codec = candidate.video.video_codec
        audio_codec = (
            candidate.audio.audio_codec
            if candidate.audio is not None
            else candidate.video.audio_codec
        )
        if profile is VideoProfile.COMPATIBILITY_MAX:
            return "mp4", not _is_h264(video_codec)
        if _container_supports(candidate.video.ext, video_codec, audio_codec):
            return candidate.video.ext, False
        if _container_supports("webm", video_codec, audio_codec):
            return "webm", False
        return "mkv", False

    def _warnings(
        self,
        candidate: _Candidate,
        profile: VideoProfile,
        transcode: bool,
    ) -> tuple[str, ...]:
        warnings: list[str] = []
        if transcode:
            warnings.append(
                "Esta combinação exige recodificação de vídeo para máxima compatibilidade; "
                "isso consome mais CPU/tempo e pode causar perda de qualidade."
            )
        audio_codec = (
            candidate.audio.audio_codec
            if candidate.audio is not None
            else candidate.video.audio_codec
        )
        if profile is VideoProfile.COMPATIBILITY_MAX and not _is_aac(audio_codec):
            warnings.append("O áudio será convertido para AAC para produzir um MP4 compatível.")
        if profile is VideoProfile.COMPATIBILITY_MAX and candidate.video.is_hdr:
            warnings.append(
                "O perfil de compatibilidade pode não preservar HDR durante a recodificação."
            )
        return tuple(warnings)


def _unique_formats(formats: Iterable[MediaFormat]) -> tuple[MediaFormat, ...]:
    by_id: dict[str, MediaFormat] = {}
    for item in formats:
        existing = by_id.get(item.format_id)
        if existing is not None and existing != item:
            raise MediaError(
                MediaErrorCode.FORMAT_UNAVAILABLE,
                "A análise retornou identificadores de formato conflitantes.",
            )
        by_id[item.format_id] = item
    return tuple(by_id[key] for key in sorted(by_id))


def _estimate_size(
    candidate: _Candidate,
    needs_merge: bool,
    needs_remux: bool,
    transcode: bool,
    audio_transcode: bool,
) -> tuple[int | None, bool]:
    video_size = candidate.video.effective_size_bytes
    audio_size = candidate.audio.effective_size_bytes if candidate.audio is not None else None
    if video_size is None or (candidate.audio is not None and audio_size is None):
        return None, False
    combined = video_size + (audio_size or 0)
    if transcode:
        return ceil(combined * _TRANSCODE_HEADROOM), False
    if needs_merge:
        return ceil(combined * _MERGE_OVERHEAD), False
    if needs_remux or audio_transcode:
        return ceil(combined * _MERGE_OVERHEAD), False
    return combined, candidate.video.size_is_exact


def _codec(codec: str | None) -> str:
    return "" if codec is None else codec.strip().lower()


def _is_h264(codec: str | None) -> bool:
    value = _codec(codec)
    return value.startswith(("avc1", "avc3", "h264", "h.264"))


def _is_aac(codec: str | None) -> bool:
    value = _codec(codec)
    return value.startswith(("aac", "mp4a"))


def _video_codec_rank(codec: str | None) -> int:
    value = _codec(codec)
    if value.startswith(("av01", "av1")):
        return 4
    if value.startswith(("vp09", "vp9")):
        return 3
    if value.startswith(("hev1", "hvc1", "hevc", "h265", "h.265")):
        return 2
    return int(_is_h264(value))


def _audio_codec_rank(codec: str | None) -> int:
    value = _codec(codec)
    if value.startswith("opus"):
        return 3
    if _is_aac(value):
        return 2
    if value.startswith("vorbis"):
        return 1
    return 0


def _container_supports(
    container: str,
    video_codec: str | None,
    audio_codec: str | None,
) -> bool:
    normalized = container.lower().lstrip(".")
    video = _codec(video_codec)
    audio = _codec(audio_codec)
    if normalized in {"mkv", "matroska"}:
        return True
    if normalized in {"mp4", "m4v", "mov"}:
        video_ok = _is_h264(video) or video.startswith(
            ("hev1", "hvc1", "hevc", "h265", "h.265", "av01", "av1")
        )
        audio_ok = not audio or _is_aac(audio) or audio.startswith(("mp3", "alac"))
        return video_ok and audio_ok
    if normalized == "webm":
        video_ok = video.startswith(("vp8", "vp09", "vp9", "av01", "av1"))
        audio_ok = not audio or audio.startswith(("opus", "vorbis"))
        return video_ok and audio_ok
    return False

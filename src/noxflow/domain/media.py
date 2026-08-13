"""Framework-independent media formats, profiles, plans and errors for M5."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from enum import IntEnum, StrEnum
from math import isfinite

from noxflow.domain.errors import NoxFlowError, ValidationError


class VideoProfile(StrEnum):
    """User-facing video selection policies."""

    COMPATIBILITY_MAX = "compatibility_max"
    BEST_AVAILABLE = "best_available"
    RESOLUTION = "resolution"


class MP3Bitrate(IntEnum):
    """Supported constant-bitrate MP3 targets, in kilobits per second."""

    KBPS_128 = 128
    KBPS_192 = 192
    KBPS_256 = 256
    KBPS_320 = 320


class MediaErrorCode(StrEnum):
    FORMAT_UNAVAILABLE = "format_unavailable"
    QUALITY_UNAVAILABLE = "quality_unavailable"
    NO_AUDIO_STREAM = "no_audio_stream"
    NO_VIDEO_STREAM = "no_video_stream"
    FFMPEG_UNAVAILABLE = "ffmpeg_unavailable"
    FFMPEG_FAILED = "ffmpeg_failed"
    FFPROBE_UNAVAILABLE = "ffprobe_unavailable"
    FFPROBE_FAILED = "ffprobe_failed"
    MEDIA_INVALID = "media_invalid"
    DURATION_MISMATCH = "duration_mismatch"
    DOWNLOAD_FAILED = "download_failed"
    NETWORK_ERROR = "network_error"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    INSUFFICIENT_SPACE = "insufficient_space"
    DISK_FULL = "disk_full"
    DESTINATION_UNAVAILABLE = "destination_unavailable"
    PERMISSION_DENIED = "permission_denied"
    METADATA_FAILED = "metadata_failed"
    THUMBNAIL_FAILED = "thumbnail_failed"
    MERGE_FAILED = "merge_failed"
    TRANSCODE_REQUIRED = "transcode_required"


class MediaError(NoxFlowError):
    def __init__(
        self,
        code: MediaErrorCode,
        user_message: str,
        *,
        technical_detail: str | None = None,
    ) -> None:
        super().__init__(user_message)
        self.code = code
        self.user_message = user_message
        self.technical_detail = technical_detail


@dataclass(frozen=True, slots=True)
class MediaFormat:
    """The useful normalized subset of one real external media format."""

    format_id: str
    ext: str
    width: int | None = None
    height: int | None = None
    fps: float | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    dynamic_range: str | None = None
    filesize: int | None = None
    filesize_approx: int | None = None
    video_bitrate_kbps: float | None = None
    audio_bitrate_kbps: float | None = None

    def __post_init__(self) -> None:
        if not self.format_id.strip():
            raise ValidationError("identificador de formato vazio")
        normalized_ext = self.ext.strip().lower().lstrip(".")
        if not normalized_ext or not normalized_ext.isalnum():
            raise ValidationError("extensão de formato inválida")
        object.__setattr__(self, "ext", normalized_ext)
        for name in ("width", "height", "filesize", "filesize_approx"):
            value = getattr(self, name)
            if value is not None and (isinstance(value, bool) or value <= 0):
                raise ValidationError(f"{name} inválido")
        for name in ("fps", "video_bitrate_kbps", "audio_bitrate_kbps"):
            value = getattr(self, name)
            if value is not None and (isinstance(value, bool) or not isfinite(value) or value <= 0):
                raise ValidationError(f"{name} inválido")
        if not self.has_video and not self.has_audio:
            raise ValidationError("formato sem stream de vídeo ou áudio")

    @property
    def has_video(self) -> bool:
        return _present_codec(self.video_codec)

    @property
    def has_audio(self) -> bool:
        return _present_codec(self.audio_codec)

    @property
    def is_video_only(self) -> bool:
        return self.has_video and not self.has_audio

    @property
    def is_audio_only(self) -> bool:
        return self.has_audio and not self.has_video

    @property
    def is_progressive(self) -> bool:
        return self.has_video and self.has_audio

    @property
    def is_hdr(self) -> bool:
        if self.dynamic_range is None:
            return False
        value = self.dynamic_range.strip().lower()
        return value not in {"", "sdr", "standard", "none", "unknown"}

    @property
    def effective_size_bytes(self) -> int | None:
        return self.filesize if self.filesize is not None else self.filesize_approx

    @property
    def size_is_exact(self) -> bool:
        return self.filesize is not None


@dataclass(frozen=True, slots=True)
class VideoProfileRequest:
    profile: VideoProfile = VideoProfile.COMPATIBILITY_MAX
    target_height: int | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.profile, VideoProfile):
            raise ValidationError("perfil de vídeo inválido")
        if self.profile is VideoProfile.RESOLUTION:
            if (
                self.target_height is None
                or isinstance(self.target_height, bool)
                or self.target_height <= 0
            ):
                raise ValidationError("o perfil de resolução exige altura válida")
        elif self.target_height is not None:
            raise ValidationError("altura-alvo só é válida para o perfil de resolução")


@dataclass(frozen=True, slots=True)
class VideoOutputPlan:
    """Canonical, adapter-ready result of a video profile selection."""

    profile: VideoProfile
    target_height: int
    video_format_id: str
    audio_format_id: str | None
    output_container: str
    needs_merge: bool
    needs_remux: bool
    needs_video_transcode: bool
    estimated_size_bytes: int | None
    estimated_size_is_exact: bool
    warnings: tuple[str, ...] = ()
    needs_audio_transcode: bool = False

    def __post_init__(self) -> None:
        if self.target_height <= 0 or not self.video_format_id.strip():
            raise ValidationError("plano de vídeo incompleto")
        container = self.output_container.strip().lower().lstrip(".")
        if not container or not container.isalnum():
            raise ValidationError("contêiner final inválido")
        object.__setattr__(self, "output_container", container)
        if self.needs_merge != (self.audio_format_id is not None):
            raise ValidationError("estado de merge incoerente")
        if self.estimated_size_bytes is not None and self.estimated_size_bytes <= 0:
            raise ValidationError("estimativa de tamanho inválida")
        if self.estimated_size_is_exact and self.estimated_size_bytes is None:
            raise ValidationError("tamanho exato ausente")
        object.__setattr__(self, "warnings", tuple(self.warnings))

    @property
    def format_selector(self) -> str:
        if self.audio_format_id is None:
            return self.video_format_id
        return f"{self.video_format_id}+{self.audio_format_id}"


@dataclass(frozen=True, slots=True)
class MP3Profile:
    bitrate: MP3Bitrate = MP3Bitrate.KBPS_192
    embed_metadata: bool = True
    embed_thumbnail: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.bitrate, MP3Bitrate):
            raise ValidationError("bitrate MP3 inválido")


@dataclass(frozen=True, slots=True)
class MediaMetadata:
    video_id: str
    title: str
    channel: str | None = None
    upload_date: date | None = None
    source_url: str | None = None
    duration_seconds: float | None = None
    thumbnail_url: str | None = None

    def __post_init__(self) -> None:
        if not self.video_id.strip() or not self.title.strip():
            raise ValidationError("metadados de mídia obrigatórios inválidos")
        if self.duration_seconds is not None and (
            isinstance(self.duration_seconds, bool)
            or not isfinite(self.duration_seconds)
            or self.duration_seconds < 0
        ):
            raise ValidationError("duração de mídia inválida")
        for name in ("source_url", "thumbnail_url"):
            value = getattr(self, name)
            if value is not None and not value.startswith(("http://", "https://")):
                raise ValidationError(f"{name} inválida")


def _present_codec(codec: str | None) -> bool:
    return codec is not None and codec.strip().lower() not in {"", "none"}

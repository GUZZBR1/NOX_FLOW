"""Typed boundary for FFmpeg processing and ffprobe integrity verification."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from math import isfinite
from pathlib import Path
from typing import Protocol

from noxflow.domain.media import MediaMetadata, MP3Bitrate, MP3Profile, VideoOutputPlan


class MediaKind(StrEnum):
    VIDEO = "video"
    MP3 = "mp3"


class ThumbnailFailurePolicy(StrEnum):
    """Whether an optional cover failure aborts MP3 creation or becomes a warning."""

    WARN = "warn"
    FAIL = "fail"


class MediaStreamKind(StrEnum):
    VIDEO = "video"
    AUDIO = "audio"
    OTHER = "other"


@dataclass(frozen=True, slots=True)
class ToolPreflight:
    ffmpeg_path: Path | None
    ffprobe_path: Path | None
    ffmpeg_version: str | None = None
    ffprobe_version: str | None = None

    @property
    def ffmpeg_available(self) -> bool:
        return self.ffmpeg_path is not None and self.ffmpeg_version is not None

    @property
    def ffprobe_available(self) -> bool:
        return self.ffprobe_path is not None and self.ffprobe_version is not None


@dataclass(frozen=True, slots=True)
class MediaProcessingRequest:
    """Concrete staging inputs and one canonical processing policy."""

    input_path: Path
    output_path: Path
    video_plan: VideoOutputPlan | None = None
    audio_input_path: Path | None = None
    mp3_profile: MP3Profile | None = None
    metadata: MediaMetadata | None = None
    thumbnail_path: Path | None = None
    thumbnail_failure_policy: ThumbnailFailurePolicy = ThumbnailFailurePolicy.WARN

    def __post_init__(self) -> None:
        is_video = self.video_plan is not None
        is_mp3 = self.mp3_profile is not None
        if is_video == is_mp3:
            raise ValueError("a solicitação deve ser de vídeo ou MP3, exclusivamente")
        if self.input_path == self.output_path:
            raise ValueError("entrada e saída de processamento devem ser diferentes")
        if is_video:
            assert self.video_plan is not None
            if self.metadata is not None or self.thumbnail_path is not None:
                raise ValueError("metadados/capa são exclusivos da solicitação MP3")
            if self.video_plan.needs_merge != (self.audio_input_path is not None):
                raise ValueError("as entradas não correspondem ao plano de merge")
        else:
            if self.audio_input_path is not None:
                raise ValueError("MP3 recebe uma única fonte de áudio")
            if self.metadata is None:
                raise ValueError("a solicitação MP3 exige metadados da origem")
            assert self.mp3_profile is not None
            if not self.mp3_profile.embed_thumbnail and self.thumbnail_path is not None:
                raise ValueError("capa fornecida para perfil que não a incorpora")

    @property
    def kind(self) -> MediaKind:
        return MediaKind.VIDEO if self.video_plan is not None else MediaKind.MP3


@dataclass(frozen=True, slots=True)
class ProcessingResult:
    path: Path
    warnings: tuple[str, ...] = ()
    thumbnail_embedded: bool = False


@dataclass(frozen=True, slots=True)
class MediaStream:
    index: int
    kind: MediaStreamKind
    codec_name: str | None
    duration_seconds: float | None
    bitrate_bps: int | None
    width: int | None = None
    height: int | None = None
    attached_picture: bool = False


@dataclass(frozen=True, slots=True)
class MediaProbe:
    format_names: tuple[str, ...]
    duration_seconds: float
    size_bytes: int
    bitrate_bps: int | None
    streams: tuple[MediaStream, ...]
    tags: tuple[tuple[str, str], ...] = ()

    def tag(self, name: str) -> str | None:
        wanted = name.casefold()
        return next((value for key, value in self.tags if key.casefold() == wanted), None)


@dataclass(frozen=True, slots=True)
class MediaExpectation:
    kind: MediaKind
    container: str
    expected_duration_seconds: float | None = None
    require_audio: bool = True
    expected_video_codec: str | None = None
    expected_audio_codec: str | None = None
    mp3_bitrate: MP3Bitrate | None = None
    metadata: MediaMetadata | None = None
    expect_thumbnail: bool = False
    minimum_size_bytes: int = 256

    def __post_init__(self) -> None:
        container = self.container.strip().lower().lstrip(".")
        if not container or not container.isalnum():
            raise ValueError("contêiner esperado inválido")
        object.__setattr__(self, "container", container)
        if self.minimum_size_bytes <= 0:
            raise ValueError("tamanho mínimo deve ser positivo")
        if self.expected_duration_seconds is not None and (
            not isfinite(self.expected_duration_seconds) or self.expected_duration_seconds < 0
        ):
            raise ValueError("duração esperada inválida")
        for name in ("expected_video_codec", "expected_audio_codec"):
            value = getattr(self, name)
            if value is not None and not value.strip():
                raise ValueError("codec esperado vazio")
        if self.kind is MediaKind.MP3:
            if self.mp3_bitrate is None:
                raise ValueError("validação MP3 exige bitrate alvo")
        elif self.mp3_bitrate is not None or self.expect_thumbnail:
            raise ValueError("bitrate/capa são exclusivos da validação MP3")


@dataclass(frozen=True, slots=True)
class MediaInspection:
    valid: bool
    path: Path
    probe: MediaProbe | None
    failures: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


class MediaProcessor(Protocol):
    def preflight(
        self,
        *,
        require_ffmpeg: bool = True,
        require_ffprobe: bool = True,
    ) -> ToolPreflight: ...

    def process(self, request: MediaProcessingRequest) -> ProcessingResult: ...

    def verify(self, path: Path, expectation: MediaExpectation) -> MediaInspection: ...

    def cancel(self) -> None: ...

    def reset(self) -> None: ...

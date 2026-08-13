from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from noxflow.domain.media import MP3Bitrate, VideoProfile
from noxflow.domain.transcript import TrackType, TranscriptFormat


class LogLevel(StrEnum):
    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"


@dataclass(frozen=True, slots=True)
class AppConfig:
    log_level: LogLevel = LogLevel.INFO
    destination: Path | None = None
    queue_concurrency: int = 2
    default_video_profile: VideoProfile = VideoProfile.COMPATIBILITY_MAX
    default_mp3_bitrate: MP3Bitrate = MP3Bitrate.KBPS_192
    default_embed_thumbnail: bool = True
    default_transcript_format: TranscriptFormat = TranscriptFormat.TXT
    default_subtitle_language: str = "pt"
    default_subtitle_track_type: TrackType = TrackType.MANUAL
    allow_subtitle_type_fallback: bool = True

    def __post_init__(self) -> None:
        if not isinstance(self.log_level, LogLevel):
            raise ValueError("nível de log inválido")
        if self.destination is not None and (
            not isinstance(self.destination, Path)
            or not str(self.destination).strip()
            or not self.destination.is_absolute()
        ):
            raise ValueError("pasta de destino deve usar um caminho absoluto válido")
        if isinstance(self.queue_concurrency, bool) or not 1 <= self.queue_concurrency <= 4:
            raise ValueError("concorrência deve estar entre 1 e 4")
        if not isinstance(self.default_video_profile, VideoProfile):
            raise ValueError("perfil padrão de vídeo inválido")
        if not isinstance(self.default_mp3_bitrate, MP3Bitrate):
            raise ValueError("bitrate padrão de áudio inválido")
        if not isinstance(self.default_embed_thumbnail, bool):
            raise ValueError("preferência de capa inválida")
        if not isinstance(self.default_transcript_format, TranscriptFormat):
            raise ValueError("formato padrão de legenda inválido")
        if (
            not isinstance(self.default_subtitle_language, str)
            or not self.default_subtitle_language.strip()
        ):
            raise ValueError("idioma padrão de legenda inválido")
        if not isinstance(self.default_subtitle_track_type, TrackType):
            raise ValueError("tipo padrão de legenda inválido")
        if not isinstance(self.allow_subtitle_type_fallback, bool):
            raise ValueError("preferência de fallback de legenda inválida")

        object.__setattr__(
            self, "default_subtitle_language", self.default_subtitle_language.strip()
        )

    def effective_destination(self, fallback: Path) -> Path:
        return self.destination if self.destination is not None else fallback


@dataclass(frozen=True, slots=True)
class AppPaths:
    data: Path
    config: Path
    logs: Path
    cache: Path
    temporary: Path
    database: Path
    results: Path

    def directories(self) -> tuple[Path, ...]:
        return self.data, self.config, self.logs, self.cache, self.temporary, self.results

    def with_results(self, results: Path) -> AppPaths:
        return AppPaths(
            data=self.data,
            config=self.config,
            logs=self.logs,
            cache=self.cache,
            temporary=self.temporary,
            database=self.database,
            results=results,
        )

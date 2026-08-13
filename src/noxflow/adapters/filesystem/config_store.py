from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from noxflow.config.models import AppConfig, LogLevel
from noxflow.domain.errors import ConfigurationError
from noxflow.domain.media import MP3Bitrate, VideoProfile
from noxflow.domain.transcript import TrackType, TranscriptFormat

_FIELDS = {
    "log_level",
    "destination",
    "queue_concurrency",
    "default_video_profile",
    "default_mp3_bitrate",
    "default_embed_thumbnail",
    "default_transcript_format",
    "default_subtitle_language",
    "default_subtitle_track_type",
    "allow_subtitle_type_fallback",
}


class JsonConfigurationStore:
    def load(self, path: Path) -> AppConfig:
        try:
            if not path.exists():
                if path.parent.exists() and not path.parent.is_dir():
                    raise OSError("o diretório de configuração é inválido")
                return AppConfig()
            payload = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise ValueError("a raiz deve ser um objeto")
            unknown = set(payload) - _FIELDS
            if unknown:
                raise ValueError(f"campos desconhecidos: {', '.join(sorted(unknown))}")
            destination = payload.get("destination")
            if destination is not None and not isinstance(destination, str):
                raise ValueError("destination deve ser texto ou null")
            return AppConfig(
                log_level=LogLevel(str(payload.get("log_level", "INFO")).upper()),
                destination=Path(destination) if destination is not None else None,
                queue_concurrency=_integer(payload, "queue_concurrency", 2),
                default_video_profile=VideoProfile(
                    _string(payload, "default_video_profile", VideoProfile.COMPATIBILITY_MAX.value)
                ),
                default_mp3_bitrate=MP3Bitrate(
                    _integer(payload, "default_mp3_bitrate", int(MP3Bitrate.KBPS_192))
                ),
                default_embed_thumbnail=_boolean(payload, "default_embed_thumbnail", True),
                default_transcript_format=TranscriptFormat(
                    _string(payload, "default_transcript_format", TranscriptFormat.TXT.value)
                ),
                default_subtitle_language=_string(payload, "default_subtitle_language", "pt"),
                default_subtitle_track_type=TrackType(
                    _string(payload, "default_subtitle_track_type", TrackType.MANUAL.value)
                ),
                allow_subtitle_type_fallback=_boolean(
                    payload, "allow_subtitle_type_fallback", True
                ),
            )
        except (OSError, ValueError, json.JSONDecodeError) as error:
            raise ConfigurationError(
                "O arquivo de configuração é inválido ou inacessível."
            ) from error

    def save(self, path: Path, config: AppConfig) -> None:
        payload = json.dumps(
            {
                "log_level": config.log_level.value,
                "destination": str(config.destination) if config.destination is not None else None,
                "queue_concurrency": config.queue_concurrency,
                "default_video_profile": config.default_video_profile.value,
                "default_mp3_bitrate": int(config.default_mp3_bitrate),
                "default_embed_thumbnail": config.default_embed_thumbnail,
                "default_transcript_format": config.default_transcript_format.value,
                "default_subtitle_language": config.default_subtitle_language,
                "default_subtitle_track_type": config.default_subtitle_track_type.value,
                "allow_subtitle_type_fallback": config.allow_subtitle_type_fallback,
            },
            ensure_ascii=False,
            indent=2,
        )
        temporary: Path | None = None
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{path.name}.", suffix=".tmp", dir=path.parent
            )
            temporary = Path(temporary_name)
            with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(payload)
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            temporary.replace(path)
        except OSError as error:
            raise ConfigurationError("Não foi possível gravar a configuração.") from error
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)


def _string(payload: dict[object, object], key: str, default: str) -> str:
    value = payload.get(key, default)
    if not isinstance(value, str):
        raise ValueError(f"{key} deve ser texto")
    return value


def _integer(payload: dict[object, object], key: str, default: int) -> int:
    value = payload.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{key} deve ser inteiro")
    return value


def _boolean(payload: dict[object, object], key: str, default: bool) -> bool:
    value = payload.get(key, default)
    if not isinstance(value, bool):
        raise ValueError(f"{key} deve ser booleano")
    return value

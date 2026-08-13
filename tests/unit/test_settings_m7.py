from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from noxflow.adapters.filesystem.config_store import JsonConfigurationStore
from noxflow.application.settings import SettingsService, validate_destination
from noxflow.config.models import AppConfig
from noxflow.domain.errors import ConfigurationError
from noxflow.domain.media import MP3Bitrate, VideoProfile
from noxflow.domain.transcript import TrackType, TranscriptFormat


def test_m7_defaults_are_real_and_explicit() -> None:
    config = AppConfig()
    assert config.queue_concurrency == 2
    assert config.default_video_profile is VideoProfile.COMPATIBILITY_MAX
    assert config.default_mp3_bitrate is MP3Bitrate.KBPS_192
    assert config.default_embed_thumbnail is True
    assert config.default_transcript_format is TranscriptFormat.TXT
    assert config.default_subtitle_language == "pt"
    assert config.default_subtitle_track_type is TrackType.MANUAL
    assert config.allow_subtitle_type_fallback is True


@pytest.mark.parametrize("limit", [1, 4])
def test_concurrency_boundaries_persist_after_restart(tmp_path: Path, limit: int) -> None:
    destination = tmp_path / "saída com espaço"
    path = tmp_path / "config" / "config.json"
    service = SettingsService(JsonConfigurationStore(), path, tmp_path / "default")
    expected = replace(AppConfig(), destination=destination, queue_concurrency=limit)
    service.save(expected)

    restarted = SettingsService(JsonConfigurationStore(), path, tmp_path / "other")
    assert restarted.load() == expected
    assert destination.is_dir()


@pytest.mark.parametrize("limit", [0, 5, True])
def test_invalid_concurrency_is_rejected(limit: int) -> None:
    with pytest.raises(ValueError, match="concorrência"):
        AppConfig(queue_concurrency=limit)


def test_relative_destination_is_rejected() -> None:
    with pytest.raises(ValueError, match="absoluto"):
        AppConfig(destination=Path("downloads"))


def test_invalid_destination_does_not_destroy_valid_configuration(tmp_path: Path) -> None:
    config_path = tmp_path / "config.json"
    valid_destination = tmp_path / "válido"
    service = SettingsService(JsonConfigurationStore(), config_path, tmp_path / "default")
    valid = replace(AppConfig(), destination=valid_destination, queue_concurrency=3)
    service.save(valid)
    previous_bytes = config_path.read_bytes()

    invalid_destination = tmp_path / "arquivo"
    invalid_destination.write_text("não é pasta", encoding="utf-8")
    with pytest.raises(ConfigurationError, match="não é uma pasta"):
        service.save(replace(valid, destination=invalid_destination))

    assert config_path.read_bytes() == previous_bytes
    assert service.load() == valid


def test_destination_validation_can_require_existing_path(tmp_path: Path) -> None:
    missing = tmp_path / "ausente"
    with pytest.raises(ConfigurationError, match="não existe"):
        validate_destination(missing, create=False)
    assert validate_destination(missing, create=True) == missing.resolve()


def test_strict_json_types_reject_bool_as_integer_without_overwrite(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_text('{"queue_concurrency": true}', encoding="utf-8")
    with pytest.raises(ConfigurationError, match="inválido"):
        JsonConfigurationStore().load(path)

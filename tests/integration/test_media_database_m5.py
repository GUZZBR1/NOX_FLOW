from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import inspect

from noxflow.adapters.database.gateway import SqliteDatabaseGateway
from noxflow.ports.media_storage import MediaArtifactKey, MediaArtifactType


def video_key(height: int) -> MediaArtifactKey:
    return MediaArtifactKey(
        "abcdefghijk",
        MediaArtifactType.VIDEO,
        f"resolution:{height}",
        "mp4",
        target_height=height,
        format_selector=str(height),
    )


def audio_key(bitrate: int) -> MediaArtifactKey:
    return MediaArtifactKey(
        "abcdefghijk",
        MediaArtifactType.AUDIO,
        f"mp3:{bitrate}",
        "mp3",
        audio_codec="mp3",
        audio_bitrate_kbps=bitrate,
    )


def test_m5_migration_persists_distinct_video_qualities_and_mp3_bitrates(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "media.sqlite3")
    try:
        assert gateway.migrate() == "0005_queue_technical_detail"
        gateway.upsert_video(external_id="abcdefghijk")
        keys = (video_key(720), video_key(1080), audio_key(192), audio_key(320))

        records = tuple(
            gateway.register_media_artifact(
                key, relative_path=f"media/{index}", size_bytes=index + 1
            )
            for index, key in enumerate(keys)
        )

        assert len({record.id for record in records}) == 4
    finally:
        gateway.close()


def test_m5_integrity_states_allow_missing_and_invalid_media_to_regenerate(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "integrity.sqlite3")
    try:
        gateway.migrate()
        gateway.upsert_video(external_id="abcdefghijk")
        key = video_key(720)
        gateway.register_media_artifact(key, relative_path="missing.mp4", size_bytes=100)

        missing = gateway.mark_media_artifact_missing(key)
        invalid = gateway.mark_media_artifact_invalid(key)

        assert missing is not None and missing.integrity == "missing"
        assert invalid is not None and invalid.integrity == "invalid"
    finally:
        gateway.close()


def test_m5_downgrade_removes_only_media_artifacts(tmp_path: Path) -> None:
    database = tmp_path / "downgrade.sqlite3"
    gateway = SqliteDatabaseGateway(database)
    gateway.migrate()
    gateway.close()
    config = Config()
    config.set_main_option("script_location", "src/noxflow/adapters/database/migrations")
    config.set_main_option("sqlalchemy.url", f"sqlite:///{database}")

    command.downgrade(config, "0002_m4_transcripts")

    gateway = SqliteDatabaseGateway(database)
    try:
        tables = set(inspect(gateway.engine).get_table_names())
        assert "media_artifacts" not in tables
        assert "transcript_artifacts" in tables
    finally:
        gateway.close()

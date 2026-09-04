from __future__ import annotations

from importlib.resources import as_file, files
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from noxflow.adapters.database.gateway import (
    DiscoveredSubtitleTrack,
    SqliteDatabaseGateway,
    TranscriptArtifactKey,
)
from noxflow.domain.errors import PersistenceError


def _upgrade_to(database: Path, revision: str) -> None:
    migration_resource = files("noxflow.adapters.database.migrations")
    with as_file(migration_resource) as migration_path:
        config = Config()
        config.set_main_option("script_location", str(migration_path))
        config.set_main_option("sqlalchemy.url", f"sqlite:///{database}")
        command.upgrade(config, revision)


def _downgrade_to(database: Path, revision: str) -> None:
    migration_resource = files("noxflow.adapters.database.migrations")
    with as_file(migration_resource) as migration_path:
        config = Config()
        config.set_main_option("script_location", str(migration_path))
        config.set_main_option("sqlalchemy.url", f"sqlite:///{database}")
        command.downgrade(config, revision)


def _key(
    *,
    language: str = "pt-BR",
    track_type: str = "manual",
    transcript_format: str = "srt",
    schema_version: str = "transcript_v1",
) -> TranscriptArtifactKey:
    return TranscriptArtifactKey(
        video_external_id="youtube-001",
        artifact_type="transcript",
        language=language,
        track_type=track_type,
        transcript_format=transcript_format,
        schema_version=schema_version,
    )


def test_m3_database_upgrades_without_data_loss(tmp_path: Path) -> None:
    path = tmp_path / "upgrade.sqlite3"
    _upgrade_to(path, "0001_m1_foundation")
    with SqliteDatabaseGateway(path).engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO videos(id, external_id, title) "
                "VALUES ('v-before-m4', 'existing-video', 'Preservado')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO subtitle_tracks"
                "(id, video_id, language, kind, display_name, is_original) "
                "VALUES ('t-before-m4', 'v-before-m4', 'pt-BR', 'manual', 'Português', 1)"
            )
        )

    gateway = SqliteDatabaseGateway(path)
    try:
        assert gateway.migrate() == "0005_queue_technical_detail"
        assert gateway.diagnose().available
        with gateway.engine.connect() as connection:
            video = connection.execute(
                text("SELECT external_id, title FROM videos WHERE id = 'v-before-m4'")
            ).one()
            track = connection.execute(
                text(
                    "SELECT language, kind, availability, source_format, source_reference "
                    "FROM subtitle_tracks WHERE id = 't-before-m4'"
                )
            ).one()
        assert video == ("existing-video", "Preservado")
        assert track == ("pt-BR", "manual", "unknown", None, None)
    finally:
        gateway.close()


def test_m4_downgrade_restores_m3_contract_and_preserves_foundation_data(
    tmp_path: Path,
) -> None:
    path = tmp_path / "downgrade.sqlite3"
    _upgrade_to(path, "0001_m1_foundation")
    gateway = SqliteDatabaseGateway(path)
    try:
        gateway.migrate()
        gateway.upsert_video(external_id="preserved-after-downgrade", title="Fundação")
        gateway.close()
        _downgrade_to(path, "0001_m1_foundation")
        gateway = SqliteDatabaseGateway(path)
        inspector = inspect(gateway.engine)
        assert "transcript_artifacts" not in inspector.get_table_names()
        assert {column["name"] for column in inspector.get_columns("subtitle_tracks")}.isdisjoint(
            {"availability", "source_format", "source_reference"}
        )
        with gateway.engine.connect() as connection:
            assert (
                connection.execute(
                    text("SELECT title FROM videos WHERE external_id = 'preserved-after-downgrade'")
                ).scalar_one()
                == "Fundação"
            )
            assert (
                connection.execute(text("SELECT schema_version FROM schema_info")).scalar_one() == 1
            )
    finally:
        gateway.close()


def test_video_and_discovered_tracks_are_upserted_transactionally(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "tracks.sqlite3")
    try:
        gateway.migrate()
        first = gateway.upsert_video(external_id="youtube-001", title="Primeiro título")
        second = gateway.upsert_video(external_id="youtube-001", title="Título atualizado")
        assert second.id == first.id
        assert second.title == "Título atualizado"

        tracks = gateway.upsert_subtitle_tracks(
            video_external_id="youtube-001",
            tracks=(
                DiscoveredSubtitleTrack(
                    language="pt-BR",
                    track_type="manual",
                    display_name="Português (Brasil)",
                    source_format="vtt",
                    source_reference="https://example.invalid/manual.vtt",
                ),
                DiscoveredSubtitleTrack(
                    language="pt-BR",
                    track_type="automatic",
                    display_name="Português (Brasil)",
                    source_format="json3",
                    source_reference="https://example.invalid/automatic.json3",
                ),
            ),
        )
        assert {(track.language, track.track_type) for track in tracks} == {
            ("pt-BR", "manual"),
            ("pt-BR", "automatic"),
        }

        remaining = gateway.upsert_subtitle_tracks(
            video_external_id="youtube-001",
            tracks=(
                DiscoveredSubtitleTrack(
                    language="pt-BR",
                    track_type="manual",
                    source_format="srt",
                ),
            ),
        )
        assert [(track.track_type, track.source_format) for track in remaining] == [
            ("manual", "srt")
        ]
        with gateway.engine.connect() as connection:
            automatic_status = connection.execute(
                text(
                    "SELECT availability FROM subtitle_tracks "
                    "WHERE video_id = :video_id AND kind = 'automatic'"
                ),
                {"video_id": first.id},
            ).scalar_one()
        assert automatic_status == "unavailable"
    finally:
        gateway.close()


def test_explicit_transaction_rolls_back_video_and_tracks(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "atomic.sqlite3")
    try:
        gateway.migrate()
        with pytest.raises(RuntimeError, match="cancelar"), gateway.transaction() as transaction:
            transaction.upsert_video(external_id="youtube-001")
            transaction.upsert_subtitle_tracks(
                video_external_id="youtube-001",
                tracks=(DiscoveredSubtitleTrack("pt-BR", "manual"),),
            )
            raise RuntimeError("cancelar transação")
        with gateway.engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM videos")).scalar_one() == 0
            assert (
                connection.execute(text("SELECT count(*) FROM subtitle_tracks")).scalar_one() == 0
            )
    finally:
        gateway.close()


def test_artifact_identity_covers_all_duplicate_dimensions(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "artifacts.sqlite3")
    try:
        gateway.migrate()
        gateway.upsert_video(external_id="youtube-001")
        keys = (
            _key(),
            _key(track_type="automatic"),
            _key(transcript_format="txt"),
            _key(transcript_format="json"),
            _key(language="en"),
            _key(schema_version="transcript_v2"),
        )
        records = tuple(
            gateway.register_transcript_artifact(
                key,
                relative_path=f"Transcricoes/{index}.{key.transcript_format}",
                size_bytes=100 + index,
            )
            for index, key in enumerate(keys)
        )
        assert len({record.id for record in records}) == len(keys)

        updated = gateway.register_transcript_artifact(
            keys[0], relative_path="Transcricoes/replaced.srt", size_bytes=999
        )
        assert updated.id == records[0].id
        assert updated.relative_path == "Transcricoes/replaced.srt"
        with gateway.engine.connect() as connection:
            assert connection.execute(
                text("SELECT count(*) FROM transcript_artifacts")
            ).scalar_one() == len(keys)
    finally:
        gateway.close()


def test_missing_and_invalid_artifacts_do_not_remain_completed(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "integrity.sqlite3")
    try:
        gateway.migrate()
        gateway.upsert_video(external_id="youtube-001")
        key = _key()
        completed = gateway.register_transcript_artifact(
            key, relative_path="Transcricoes/video.srt", size_bytes=128
        )
        assert completed.status == "completed"
        assert completed.integrity == "valid"

        missing = gateway.mark_transcript_artifact_missing(key)
        assert missing is not None
        assert (missing.status, missing.integrity) == ("missing", "missing")
        assert gateway.mark_transcript_artifact_missing(_key(language="ja")) is None

        invalid = gateway.update_transcript_artifact_state(
            key,
            status="failed",
            integrity="invalid",
            relative_path="Transcricoes/video.srt",
            size_bytes=0,
            error_code="VALIDATION_FAILED",
        )
        assert invalid.status == "failed"
        assert invalid.integrity == "invalid"
        assert invalid.error_code == "VALIDATION_FAILED"
    finally:
        gateway.close()


def test_completed_artifact_requires_valid_non_empty_file_metadata(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "constraints.sqlite3")
    try:
        gateway.migrate()
        gateway.upsert_video(external_id="youtube-001")
        with pytest.raises(PersistenceError) as captured:
            gateway.register_transcript_artifact(
                _key(), relative_path="Transcricoes/empty.srt", size_bytes=0
            )
        assert isinstance(captured.value.__cause__, IntegrityError)
    finally:
        gateway.close()


def test_transcript_schema_has_expected_foreign_keys_and_indexes(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "schema.sqlite3")
    try:
        gateway.migrate()
        inspector = inspect(gateway.engine)
        assert inspector.get_foreign_keys("transcript_artifacts")
        assert {index["name"] for index in inspector.get_indexes("transcript_artifacts")} == {
            "ix_transcript_artifacts_status",
            "ix_transcript_artifacts_video_id",
        }
    finally:
        gateway.close()

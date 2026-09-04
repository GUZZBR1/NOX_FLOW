from __future__ import annotations

import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError, StatementError
from sqlalchemy.orm import Session

from noxflow.adapters.database.gateway import SqliteDatabaseGateway, transaction_probe
from noxflow.adapters.database.models import Base, VideoRow
from noxflow.domain.errors import PersistenceError

EXPECTED_TABLES = {
    "alembic_version",
    "analysis_runs",
    "artifacts",
    "artifact_tasks",
    "attempts",
    "jobs",
    "media_artifacts",
    "schema_info",
    "settings",
    "source_videos",
    "sources",
    "subtitle_tracks",
    "transcript_artifacts",
    "videos",
}


def test_initial_migration_and_second_start_are_idempotent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "diretório com espaço e ação" / "nox flow.sqlite3"
    path.parent.mkdir()
    unrelated = tmp_path / "outro diretório"
    unrelated.mkdir()
    monkeypatch.chdir(unrelated)
    gateway = SqliteDatabaseGateway(path)
    try:
        assert gateway.migrate() == "0005_queue_technical_detail"
        assert gateway.migrate() == "0005_queue_technical_detail"
        assert set(inspect(gateway.engine).get_table_names()) == EXPECTED_TABLES
        diagnostic = gateway.diagnose()
        assert diagnostic.available
        assert diagnostic.revision == "0005_queue_technical_detail"
        assert diagnostic.schema_version == 5
    finally:
        gateway.close()


def test_foreign_keys_constraints_indexes_and_minimal_persistence(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "database.sqlite3")
    try:
        gateway.migrate()
        inspector = inspect(gateway.engine)
        assert inspector.get_foreign_keys("source_videos")
        assert {index["name"] for index in inspector.get_indexes("jobs")} == {
            "ix_jobs_status_sequence",
            "ix_jobs_video_id",
        }
        with gateway.engine.begin() as connection:
            assert connection.execute(text("PRAGMA foreign_keys")).scalar_one() == 1
            connection.execute(
                text(
                    "INSERT INTO sources(id, kind, external_id, canonical_url) "
                    "VALUES ('s1', 'video', 'external-001', 'https://example.invalid')"
                )
            )
        with gateway.engine.connect() as connection:
            assert connection.execute(text("SELECT external_id FROM sources")).scalar_one() == (
                "external-001"
            )
        with pytest.raises(IntegrityError), gateway.engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO sources(id, kind, external_id, canonical_url) "
                    "VALUES ('bad', 'invalid', 'x', 'x')"
                )
            )
        with pytest.raises(IntegrityError), gateway.engine.begin() as connection:
            connection.execute(
                text("INSERT INTO settings(key, value_json) VALUES ('invalid', 'not-json')")
            )
    finally:
        gateway.close()


def test_transaction_rolls_back_on_failure(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "rollback.sqlite3")
    try:
        gateway.migrate()
        with gateway.engine.connect() as connection, pytest.raises(PersistenceError):
            transaction_probe(connection)
        with gateway.engine.connect() as connection:
            count = connection.execute(
                text("SELECT count(*) FROM settings WHERE key = 'probe'")
            ).scalar_one()
        assert count == 0
    finally:
        gateway.close()


def test_corrupt_database_is_preserved_and_fails_safely(tmp_path: Path) -> None:
    path = tmp_path / "corrupt.sqlite3"
    original = b"not a sqlite database"
    path.write_bytes(original)
    gateway = SqliteDatabaseGateway(path)
    try:
        with pytest.raises(PersistenceError):
            gateway.migrate()
        assert path.read_bytes() == original
    finally:
        gateway.close()


def test_two_initializers_converge_on_same_revision(tmp_path: Path) -> None:
    path = tmp_path / "concurrent.sqlite3"

    def migrate() -> str:
        gateway = SqliteDatabaseGateway(path)
        try:
            return gateway.migrate()
        finally:
            gateway.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        revisions = list(executor.map(lambda _: migrate(), range(2)))
    assert revisions == ["0005_queue_technical_detail", "0005_queue_technical_detail"]


def test_multiple_processes_can_initialize_same_database(tmp_path: Path) -> None:
    database = tmp_path / "processes.sqlite3"
    start = tmp_path / "start"
    program = (
        "import sys,time; from pathlib import Path; "
        "from noxflow.adapters.database.gateway import SqliteDatabaseGateway; "
        "database,start=map(Path,sys.argv[1:]); "
        "\nwhile not start.exists(): time.sleep(0.01)\n"
        "gateway=SqliteDatabaseGateway(database); "
        "\ntry: print(gateway.migrate())\nfinally: gateway.close()\n"
    )
    processes = [
        subprocess.Popen(
            [sys.executable, "-c", program, str(database), str(start)],
            cwd=tmp_path,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            shell=False,
        )
        for _ in range(4)
    ]
    start.touch()
    results = [process.communicate(timeout=20) for process in processes]
    observed = [
        (process.returncode, stdout.strip(), stderr)
        for process, (stdout, stderr) in zip(processes, results, strict=True)
    ]
    assert observed == [(0, "0005_queue_technical_detail", "")] * 4


def test_datetime_policy_round_trips_as_aware_utc(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "timezone.sqlite3")
    try:
        gateway.migrate()
        brasilia = timezone(-timedelta(hours=3))
        with Session(gateway.engine) as session:
            session.add(
                VideoRow(
                    id="v1",
                    external_id="external-v1",
                    title="Vídeo",
                    published_at=datetime(2026, 8, 11, 12, 30, tzinfo=brasilia),
                )
            )
            session.commit()
            session.expire_all()
            video = session.get(VideoRow, "v1")
            assert video is not None
            assert video.published_at == datetime(2026, 8, 11, 15, 30, tzinfo=UTC)
            assert video.created_at.tzinfo is UTC
    finally:
        gateway.close()


def test_naive_datetime_is_rejected(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "naive.sqlite3")
    try:
        gateway.migrate()
        with Session(gateway.engine) as session, pytest.raises(StatementError, match="timezone"):
            session.add(
                VideoRow(
                    id="v1",
                    external_id="external-v1",
                    published_at=datetime(2026, 8, 11, 12, 30),
                )
            )
            session.commit()
    finally:
        gateway.close()


def test_unknown_alembic_revision_fails_safely(tmp_path: Path) -> None:
    path = tmp_path / "incompatible.sqlite3"
    with sqlite3.connect(path) as connection:
        connection.execute("CREATE TABLE alembic_version(version_num VARCHAR(32) NOT NULL)")
        connection.execute("INSERT INTO alembic_version VALUES ('unknown_revision')")
    gateway = SqliteDatabaseGateway(path)
    try:
        with pytest.raises(PersistenceError, match="migrar"):
            gateway.migrate()
        with sqlite3.connect(path) as connection:
            revision = connection.execute("SELECT version_num FROM alembic_version").fetchone()
        assert revision == ("unknown_revision",)
    finally:
        gateway.close()


def test_current_revision_with_damaged_schema_fails_safely(tmp_path: Path) -> None:
    path = tmp_path / "damaged.sqlite3"
    gateway = SqliteDatabaseGateway(path)
    try:
        gateway.migrate()
        with gateway.engine.begin() as connection:
            connection.execute(text("DROP TABLE videos"))
        diagnostic = gateway.diagnose()
        assert not diagnostic.available
        assert diagnostic.detail == "esquema incompleto"
        with pytest.raises(PersistenceError, match="contrato"):
            gateway.migrate()
    finally:
        gateway.close()


def test_model_metadata_matches_current_migration(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "metadata.sqlite3")
    try:
        gateway.migrate()
        with gateway.engine.connect() as connection:
            context = MigrationContext.configure(
                connection,
                opts={"compare_type": True, "compare_server_default": True},
            )
            differences = compare_metadata(context, Base.metadata)
        assert differences == []
    finally:
        gateway.close()

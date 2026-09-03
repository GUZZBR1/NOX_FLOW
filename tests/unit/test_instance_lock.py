from __future__ import annotations

from pathlib import Path

import pytest

from noxflow.adapters.database.gateway import SqliteDatabaseGateway
from noxflow.adapters.filesystem.instance_lock import (
    InstanceAlreadyRunningError,
    InstanceLock,
)
from noxflow.adapters.filesystem.paths import FixedPathProvider
from noxflow.application.queue_service import QueueService
from noxflow.bootstrap.container import build_foundation


def test_instance_lock_is_exclusive_and_release_is_idempotent(tmp_path: Path) -> None:
    path = tmp_path / "dados" / "instance.lock"
    first = InstanceLock(path)
    second = InstanceLock(path)

    first.acquire()
    with pytest.raises(InstanceAlreadyRunningError):
        second.acquire()

    first.release()
    first.release()
    second.acquire()
    second.release()


def test_second_foundation_fails_before_startup_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    recovery_calls = 0
    original_recover = QueueService.recover_startup

    def record_recovery(queue: QueueService) -> int:
        nonlocal recovery_calls
        recovery_calls += 1
        return original_recover(queue)

    monkeypatch.setattr(QueueService, "recover_startup", record_recovery)
    provider = FixedPathProvider(tmp_path / "aplicativo")
    first = build_foundation(provider)
    try:
        assert recovery_calls == 1
        staging_file = first.paths.results / ".partial" / "Media" / "em-uso.part"
        staging_file.parent.mkdir(parents=True)
        staging_file.write_bytes(b"parcial")
        with pytest.raises(InstanceAlreadyRunningError):
            build_foundation(provider)
        assert recovery_calls == 1
        assert staging_file.read_bytes() == b"parcial"
    finally:
        first.close()


def test_foundation_close_releases_lock_when_called_more_than_once(tmp_path: Path) -> None:
    provider = FixedPathProvider(tmp_path / "aplicativo")
    first = build_foundation(provider)
    first.close()
    first.close()

    second = build_foundation(provider)
    second.close()


def test_foundation_retries_cleanup_before_releasing_instance_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = FixedPathProvider(tmp_path / "aplicativo")
    first = build_foundation(provider)
    original_close = first.queue.close
    attempts = 0

    def close_queue() -> bool:
        nonlocal attempts
        attempts += 1
        return False if attempts == 1 else original_close()

    monkeypatch.setattr(first.queue, "close", close_queue)
    assert not first.close()
    with pytest.raises(InstanceAlreadyRunningError):
        build_foundation(provider)

    assert first.close()
    second = build_foundation(provider)
    second.close()


def test_partial_build_failure_releases_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = FixedPathProvider(tmp_path / "aplicativo")
    original_migrate = SqliteDatabaseGateway.migrate
    attempts = 0

    def fail_once(database: SqliteDatabaseGateway) -> str:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise RuntimeError("falha injetada")
        return original_migrate(database)

    monkeypatch.setattr(SqliteDatabaseGateway, "migrate", fail_once)
    with pytest.raises(RuntimeError, match="falha injetada"):
        build_foundation(provider)

    foundation = build_foundation(provider)
    foundation.close()

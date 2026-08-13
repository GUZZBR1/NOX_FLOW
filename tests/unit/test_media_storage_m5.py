from __future__ import annotations

import errno
import os
from datetime import date
from pathlib import Path
from types import SimpleNamespace

import pytest

from noxflow.adapters.filesystem import media_storage
from noxflow.adapters.filesystem.media_storage import FilesystemMediaStorage, MediaStorageError
from noxflow.config.models import AppPaths
from noxflow.domain.media import MediaErrorCode
from noxflow.ports.media_storage import (
    MediaArtifactKey,
    MediaArtifactType,
    MediaDestination,
    MediaIntegrityState,
    MediaPublicationState,
    MediaSpaceEstimate,
)


@pytest.fixture
def storage(tmp_path: Path) -> FilesystemMediaStorage:
    return FilesystemMediaStorage(
        AppPaths(
            tmp_path / "data",
            tmp_path / "config",
            tmp_path / "logs",
            tmp_path / "cache",
            tmp_path / "temporary",
            tmp_path / "database.sqlite3",
            tmp_path / "results",
        )
    )


def video_key(height: int = 720) -> MediaArtifactKey:
    return MediaArtifactKey(
        "abcdefghijk",
        MediaArtifactType.VIDEO,
        f"resolution:{height}",
        "mp4",
        target_height=height,
        format_selector=str(height),
    )


def destination() -> MediaDestination:
    return MediaDestination("Título", "abcdefghijk", "Canal", date(2026, 8, 12))


def test_space_estimate_includes_download_output_processing_and_margin() -> None:
    estimate = MediaSpaceEstimate(
        100,
        200,
        300,
        safety_ratio=0.15,
        minimum_margin_bytes=50,
    )

    assert estimate.required_bytes == 690


def test_insufficient_space_stops_before_staging(
    storage: FilesystemMediaStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "noxflow.adapters.filesystem.media_storage.shutil.disk_usage",
        lambda path: SimpleNamespace(free=99),
    )

    with pytest.raises(MediaStorageError) as raised:
        storage.require_space(MediaSpaceEstimate(100, 100, minimum_margin_bytes=0))

    assert raised.value.code is MediaErrorCode.INSUFFICIENT_SPACE


def test_checkpoint_detects_space_loss_during_operation(
    storage: FilesystemMediaStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "noxflow.adapters.filesystem.media_storage.shutil.disk_usage",
        lambda path: SimpleNamespace(free=99),
    )

    with pytest.raises(MediaStorageError) as raised:
        storage.checkpoint_space(100)

    assert raised.value.code is MediaErrorCode.INSUFFICIENT_SPACE


def test_publish_rejects_failed_integrity_without_final_file(
    storage: FilesystemMediaStorage,
) -> None:
    staging = storage.create_staging(video_key())
    source = staging.directory / "candidate.mp4"
    source.write_bytes(b"invalid")

    with pytest.raises(MediaStorageError) as raised:
        storage.publish(staging, source, video_key(), destination(), verifier=lambda path: False)

    assert raised.value.code is MediaErrorCode.MEDIA_INVALID
    assert not list((storage._results_root).rglob("*.mp4"))


def test_publish_is_cancelled_before_final_name_appears(
    storage: FilesystemMediaStorage,
) -> None:
    staging = storage.create_staging(video_key())
    source = staging.directory / "candidate.mp4"
    source.write_bytes(b"valid")

    result = storage.publish(
        staging,
        source,
        video_key(),
        destination(),
        verifier=lambda path: True,
        is_cancelled=lambda: True,
    )

    assert result.state is MediaPublicationState.CANCELLED
    assert not list((storage._results_root).rglob("*.mp4"))


def test_successful_publish_moves_verified_file_atomically(
    storage: FilesystemMediaStorage,
) -> None:
    staging = storage.create_staging(video_key())
    source = staging.directory / "candidate.mp4"
    source.write_bytes(b"valid media")

    result = storage.publish(
        staging, source, video_key(), destination(), verifier=lambda path: True
    )

    assert result.state is MediaPublicationState.PUBLISHED
    assert result.relative_path is not None
    assert not source.exists()
    assert (storage._results_root / result.relative_path).read_bytes() == b"valid media"


def test_file_fsync_reopens_published_media_as_writable_on_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[tuple[Path, int]] = []
    synced: list[int] = []
    closed: list[int] = []

    def record_open(path: Path, flags: int) -> int:
        opened.append((path, flags))
        return 42

    monkeypatch.setattr(media_storage, "_IS_WINDOWS", True)
    monkeypatch.setattr(
        os,
        "open",
        record_open,
    )
    monkeypatch.setattr(os, "fsync", synced.append)
    monkeypatch.setattr(os, "close", closed.append)

    FilesystemMediaStorage._fsync_file(Path("published.mp4"))

    assert opened == [(Path("published.mp4"), os.O_RDWR)]
    assert synced == [42]
    assert closed == [42]


def test_file_fsync_preserves_read_only_open_on_posix(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opened: list[tuple[Path, int]] = []

    def record_open(path: Path, flags: int) -> int:
        opened.append((path, flags))
        return 42

    monkeypatch.setattr(media_storage, "_IS_WINDOWS", False)
    monkeypatch.setattr(
        os,
        "open",
        record_open,
    )
    monkeypatch.setattr(os, "fsync", lambda descriptor: None)
    monkeypatch.setattr(os, "close", lambda descriptor: None)

    FilesystemMediaStorage._fsync_file(Path("published.mp4"))

    assert opened == [(Path("published.mp4"), os.O_RDONLY)]


def test_directory_fsync_is_explicitly_unsupported_on_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(media_storage, "_IS_WINDOWS", True)

    def unexpected_open(path: Path, flags: int) -> int:
        raise AssertionError((path, flags))

    monkeypatch.setattr(os, "open", unexpected_open)

    FilesystemMediaStorage._fsync_directory(Path("results"))


def test_directory_fsync_propagates_unexpected_posix_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(media_storage, "_IS_WINDOWS", False)
    monkeypatch.setattr(os, "open", lambda path, flags: 42)

    def raise_io_error(descriptor: int) -> None:
        raise OSError(errno.EIO, f"I/O error on descriptor {descriptor}")

    monkeypatch.setattr(
        os,
        "fsync",
        raise_io_error,
    )
    monkeypatch.setattr(os, "close", lambda descriptor: None)

    with pytest.raises(OSError) as raised:
        FilesystemMediaStorage._fsync_directory(Path("results"))

    assert raised.value.errno == errno.EIO


def test_collision_preserves_existing_media(storage: FilesystemMediaStorage) -> None:
    paths: list[Path] = []
    for contents in (b"first", b"second"):
        staging = storage.create_staging(video_key())
        source = staging.directory / "candidate.mp4"
        source.write_bytes(contents)
        result = storage.publish(
            staging, source, video_key(), destination(), verifier=lambda path: True
        )
        assert result.relative_path is not None
        paths.append(result.relative_path)

    assert paths[0] != paths[1]
    assert (storage._results_root / paths[0]).read_bytes() == b"first"
    assert (storage._results_root / paths[1]).read_bytes() == b"second"


def test_path_traversal_is_reported_as_missing(storage: FilesystemMediaStorage) -> None:
    result = storage.inspect(Path("../../outside.mp4"), expected_size=1, verifier=lambda path: True)

    assert result.state is MediaIntegrityState.MISSING


@pytest.mark.parametrize("malicious", ("../../", "..\\..\\", "NUL", "CON", "AUX", ".", ".."))
def test_malicious_metadata_cannot_escape_results(
    storage: FilesystemMediaStorage, malicious: str
) -> None:
    staging = storage.create_staging(video_key())
    source = staging.directory / "candidate.mp4"
    source.write_bytes(b"valid")

    result = storage.publish(
        staging,
        source,
        video_key(),
        MediaDestination(malicious, "abcdefghijk", malicious),
        verifier=lambda path: True,
    )

    assert result.relative_path is not None
    assert (
        (storage._results_root / result.relative_path)
        .resolve()
        .is_relative_to(storage._results_root.resolve())
    )


def test_enospc_during_atomic_replace_has_no_false_final(
    storage: FilesystemMediaStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    staging = storage.create_staging(video_key())
    source = staging.directory / "candidate.mp4"
    source.write_bytes(b"valid")

    def disk_full(source: Path, target: Path) -> None:
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr("noxflow.adapters.filesystem.media_storage.os.replace", disk_full)

    with pytest.raises(MediaStorageError) as raised:
        storage.publish(staging, source, video_key(), destination(), verifier=lambda path: True)

    assert raised.value.code is MediaErrorCode.DISK_FULL
    assert not source.exists()
    assert not list((storage._results_root / "Canal" / "Videos").glob("*.mp4"))


def test_distinct_video_qualities_have_distinct_duplicate_keys() -> None:
    assert video_key(720).identity_key != video_key(1080).identity_key


def test_distinct_mp3_bitrates_have_distinct_duplicate_keys() -> None:
    def audio_key(bitrate: int) -> MediaArtifactKey:
        return MediaArtifactKey(
            "abcdefghijk",
            MediaArtifactType.AUDIO,
            f"mp3:{bitrate}",
            "mp3",
            audio_codec="mp3",
            audio_bitrate_kbps=bitrate,
        )

    assert audio_key(192).identity_key != audio_key(320).identity_key

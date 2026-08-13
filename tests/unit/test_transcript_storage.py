from __future__ import annotations

from pathlib import Path

import pytest

from noxflow.adapters.filesystem.filename import (
    build_transcript_filename,
    sanitize_filename,
    sanitize_video_id,
)
from noxflow.adapters.filesystem.paths import FixedPathProvider
from noxflow.adapters.filesystem.transcript_storage import (
    FilesystemTranscriptStorage,
    TranscriptStorageError,
    TranscriptValidationError,
)
from noxflow.ports.transcript_storage import (
    ArtifactIntegrityState,
    PublicationState,
    TranscriptArtifactKey,
)


def _key(**changes: str) -> TranscriptArtifactKey:
    values = {
        "video_external_id": "vid-ç-123",
        "artifact_type": "transcript",
        "language": "pt-BR",
        "track_type": "manual",
        "transcript_format": "srt",
        "schema_version": "transcript_v1",
    }
    values.update(changes)
    return TranscriptArtifactKey(**values)


def _valid_srt(content: str) -> bool:
    return content.startswith("1\n00:00:00,000 --> 00:00:01,000\n")


def test_artifact_key_includes_every_duplicate_dimension() -> None:
    base = _key()
    variants = {
        _key(video_external_id="other"),
        _key(artifact_type="other"),
        _key(language="en"),
        _key(track_type="automatic"),
        _key(transcript_format="json"),
        _key(schema_version="transcript_v2"),
    }
    assert len(variants) == 6
    assert base not in variants


@pytest.mark.parametrize(
    ("unsafe", "expected"),
    [
        ("../../arquivo", "_.._arquivo"),
        (r"..\..\arquivo", "_.._arquivo"),
        ("CON", "_CON"),
        ("nul.txt", "_nul.txt"),
        (" título: vídeo? ", "título_ vídeo_"),
        ("e\u0301", "é"),
    ],
)
def test_filename_sanitization_is_portable_and_unicode_normalized(
    unsafe: str, expected: str
) -> None:
    assert sanitize_filename(unsafe) == expected


def test_filename_is_bounded_and_preserves_a_stable_video_identifier() -> None:
    unsafe_id = "../" + "識" * 100
    filename = build_transcript_filename(
        title="🎬" * 300,
        video_id=unsafe_id,
        track_type="manual",
        schema_version="transcript_v1",
        extension="json",
    )
    assert len(filename.encode("utf-8")) <= 240
    assert sanitize_video_id(unsafe_id) in filename
    assert "/" not in filename
    assert "\\" not in filename


def test_publish_uses_staging_validates_then_atomically_exposes_utf8(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    paths = FixedPathProvider(tmp_path).resolve()
    storage = FilesystemTranscriptStorage(paths)
    content = "1\n00:00:00,000 --> 00:00:01,000\nOlá, 世界 👋\n"
    observations: list[tuple[bool, str]] = []

    def validator(value: str) -> bool:
        finals = list((paths.results / "Transcricoes").rglob("*.srt"))
        partials = list((paths.results / ".partial").rglob("*.partial"))
        observations.append((bool(finals), partials[0].suffix if partials else ""))
        return _valid_srt(value)

    replace_calls: list[tuple[Path, Path]] = []
    os_module = __import__("os")
    original_replace = os_module.replace
    original_fsync = os_module.fsync
    fsync_calls: list[int] = []

    def recording_replace(source: Path, destination: Path) -> None:
        replace_calls.append((Path(source), Path(destination)))
        original_replace(source, destination)

    def recording_fsync(descriptor: int) -> None:
        fsync_calls.append(descriptor)
        original_fsync(descriptor)

    monkeypatch.setattr(
        "noxflow.adapters.filesystem.transcript_storage.os.replace", recording_replace
    )
    monkeypatch.setattr("noxflow.adapters.filesystem.transcript_storage.os.fsync", recording_fsync)
    result = storage.publish(_key(), "Título / seguro", content, validator=validator)

    assert result.state is PublicationState.PUBLISHED
    assert result.relative_path is not None
    final = paths.results / result.relative_path
    assert final.read_bytes() == content.encode("utf-8")
    assert final.parent == paths.results / "Transcricoes" / "pt-BR"
    assert observations == [(False, ".partial")]
    assert fsync_calls
    assert replace_calls and replace_calls[0][0].name.endswith(".srt.partial")
    assert replace_calls[0][1] == final
    assert not list((paths.results / ".partial").rglob("*.partial"))


def test_validation_failure_leaves_no_final_or_partial(tmp_path: Path) -> None:
    paths = FixedPathProvider(tmp_path).resolve()
    storage = FilesystemTranscriptStorage(paths)

    with pytest.raises(TranscriptValidationError, match="inválida"):
        storage.publish(_key(), "Título", "corrompido", validator=_valid_srt)

    assert not list((paths.results / "Transcricoes").rglob("*.srt"))
    assert not list((paths.results / ".partial").rglob("*.partial"))


def test_cancellation_before_and_after_validation_leaves_no_final(tmp_path: Path) -> None:
    paths = FixedPathProvider(tmp_path).resolve()
    content = "1\n00:00:00,000 --> 00:00:01,000\ntexto\n"
    immediate = FilesystemTranscriptStorage(paths).publish(
        _key(), "Título", content, validator=_valid_srt, is_cancelled=lambda: True
    )
    checks = iter((False, True))
    after_validation = FilesystemTranscriptStorage(paths).publish(
        _key(), "Título", content, validator=_valid_srt, is_cancelled=lambda: next(checks)
    )

    assert immediate.state is PublicationState.CANCELLED
    assert after_validation.state is PublicationState.CANCELLED
    assert not list((paths.results / "Transcricoes").rglob("*.srt"))
    assert not list((paths.results / ".partial").rglob("*.partial"))


def test_unknown_existing_file_gets_collision_name_and_is_never_overwritten(
    tmp_path: Path,
) -> None:
    paths = FixedPathProvider(tmp_path).resolve()
    storage = FilesystemTranscriptStorage(paths)
    key = _key()
    directory = paths.results / "Transcricoes" / "pt-BR"
    directory.mkdir(parents=True)
    original_name = build_transcript_filename(
        title="Título",
        video_id=key.video_external_id,
        track_type=key.track_type,
        schema_version=key.schema_version,
        extension=key.transcript_format,
    )
    unknown = directory / original_name
    unknown.write_text("arquivo desconhecido", encoding="utf-8")
    content = "1\n00:00:00,000 --> 00:00:01,000\nnovo\n"

    result = storage.publish(key, "Título", content, validator=_valid_srt)

    assert unknown.read_text(encoding="utf-8") == "arquivo desconhecido"
    assert result.relative_path is not None
    assert result.relative_path.name.endswith(" (2).srt")


def test_markdown_logical_format_uses_md_file_extension(tmp_path: Path) -> None:
    paths = FixedPathProvider(tmp_path).resolve()
    result = FilesystemTranscriptStorage(paths).publish(
        _key(transcript_format="markdown"),
        "Título",
        "# Título\n\n## Transcrição\n\nTexto\n",
        validator=lambda content: content.startswith("# "),
    )
    assert result.relative_path is not None
    assert result.relative_path.suffix == ".md"


def test_broken_symlink_is_also_treated_as_an_unknown_collision(tmp_path: Path) -> None:
    paths = FixedPathProvider(tmp_path).resolve()
    storage = FilesystemTranscriptStorage(paths)
    key = _key()
    directory = paths.results / "Transcricoes" / "pt-BR"
    directory.mkdir(parents=True)
    original_name = build_transcript_filename(
        title="Título",
        video_id=key.video_external_id,
        track_type=key.track_type,
        schema_version=key.schema_version,
        extension=key.transcript_format,
    )
    unknown = directory / original_name
    try:
        unknown.symlink_to(directory / "missing-target")
    except OSError:
        pytest.skip("symbolic links are not available")
    content = "1\n00:00:00,000 --> 00:00:01,000\nnovo\n"

    result = storage.publish(key, "Título", content, validator=_valid_srt)

    assert unknown.is_symlink()
    assert result.relative_path is not None
    assert result.relative_path.name.endswith(" (2).srt")


def test_inspect_reports_duplicate_missing_and_invalid(tmp_path: Path) -> None:
    paths = FixedPathProvider(tmp_path).resolve()
    storage = FilesystemTranscriptStorage(paths)
    content = "1\n00:00:00,000 --> 00:00:01,000\ntexto\n"
    published = storage.publish(_key(), "Título", content, validator=_valid_srt)
    assert published.relative_path is not None
    assert published.size_bytes is not None

    duplicate = storage.inspect(
        published.relative_path,
        expected_size=published.size_bytes,
        validator=_valid_srt,
    )
    missing = storage.inspect(
        Path("Transcricoes/pt-BR/inexistente.srt"),
        expected_size=10,
        validator=_valid_srt,
    )
    invalid_size = storage.inspect(
        published.relative_path,
        expected_size=published.size_bytes + 1,
        validator=_valid_srt,
    )
    (paths.results / published.relative_path).write_bytes(b"\xff")
    invalid_utf8 = storage.inspect(
        published.relative_path,
        expected_size=1,
        validator=_valid_srt,
    )

    assert duplicate.state is ArtifactIntegrityState.DUPLICATE
    assert duplicate.size_bytes == published.size_bytes
    assert missing.state is ArtifactIntegrityState.MISSING
    assert invalid_size.state is ArtifactIntegrityState.INVALID
    assert invalid_utf8.state is ArtifactIntegrityState.INVALID


@pytest.mark.parametrize("relative", [Path("../fora.srt"), Path("/tmp/fora.srt")])
def test_inspect_blocks_paths_outside_results(tmp_path: Path, relative: Path) -> None:
    paths = FixedPathProvider(tmp_path).resolve()
    outside = tmp_path.parent / "fora.srt"
    outside.write_text("conteúdo", encoding="utf-8")
    inspection = FilesystemTranscriptStorage(paths).inspect(
        relative, expected_size=outside.stat().st_size, validator=lambda _: True
    )
    assert inspection.state is ArtifactIntegrityState.MISSING


def test_inspect_rejects_non_transcript_files_inside_results(tmp_path: Path) -> None:
    paths = FixedPathProvider(tmp_path).resolve()
    unrelated = paths.results / "other.txt"
    unrelated.write_text("valid", encoding="utf-8")
    inspection = FilesystemTranscriptStorage(paths).inspect(
        Path("other.txt"), expected_size=5, validator=lambda _: True
    )
    assert inspection.state is ArtifactIntegrityState.MISSING


def test_publish_rejects_transcript_root_symlink_outside_results(tmp_path: Path) -> None:
    paths = FixedPathProvider(tmp_path / "app").resolve()
    paths.results.mkdir(parents=True, exist_ok=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    try:
        (paths.results / "Transcricoes").symlink_to(outside, target_is_directory=True)
    except OSError:
        pytest.skip("symbolic links are not available")

    with pytest.raises(TranscriptStorageError, match=r"symlink|escapou"):
        FilesystemTranscriptStorage(paths).publish(
            _key(),
            "Título",
            "1\n00:00:00,000 --> 00:00:01,000\ntexto\n",
            validator=_valid_srt,
        )

    assert list(outside.iterdir()) == []


@pytest.mark.parametrize(
    "key",
    [
        _key(artifact_type="audio"),
        _key(transcript_format="exe"),
        _key(language=""),
    ],
)
def test_invalid_artifact_keys_are_rejected(tmp_path: Path, key: TranscriptArtifactKey) -> None:
    paths = FixedPathProvider(tmp_path).resolve()
    with pytest.raises(TranscriptStorageError):
        FilesystemTranscriptStorage(paths).publish(
            key, "Título", "conteúdo", validator=lambda _: True
        )

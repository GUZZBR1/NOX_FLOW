from __future__ import annotations

import hashlib
import os
import tempfile
import threading
from contextlib import suppress
from pathlib import Path

from noxflow.adapters.filesystem.filename import build_transcript_filename, sanitize_filename
from noxflow.config.models import AppPaths
from noxflow.domain.errors import PersistenceError
from noxflow.ports.transcript_storage import (
    ArtifactInspection,
    ArtifactIntegrityState,
    ArtifactValidator,
    CancellationCheck,
    PublicationResult,
    PublicationState,
    TranscriptArtifactKey,
)

_FORMAT_EXTENSIONS = {
    "txt": "txt",
    "markdown": "md",
    "srt": "srt",
    "vtt": "vtt",
    "json": "json",
}
_PUBLICATION_LOCK = threading.RLock()


class TranscriptStorageError(PersistenceError):
    pass


class TranscriptValidationError(TranscriptStorageError):
    pass


class FilesystemTranscriptStorage:
    """Publishes validated UTF-8 transcript artifacts under the application results path."""

    def __init__(self, paths: AppPaths) -> None:
        self._results_root = paths.results
        self._transcript_root = paths.results / "Transcricoes"
        self._staging_root = paths.results / ".partial" / "Transcricoes"
        self._lock = threading.RLock()
        self._owned_staging: set[Path] = set()

    def inspect(
        self,
        relative_path: Path,
        *,
        expected_size: int,
        validator: ArtifactValidator,
    ) -> ArtifactInspection:
        path = self._authorized_existing_path(relative_path)
        if path is None or not path.is_file():
            return ArtifactInspection(ArtifactIntegrityState.MISSING, relative_path)
        try:
            payload = path.read_bytes()
            size_bytes = len(payload)
            if expected_size <= 0 or size_bytes != expected_size:
                return ArtifactInspection(ArtifactIntegrityState.INVALID, relative_path, size_bytes)
            content = payload.decode("utf-8")
            if not self._valid_content(content, validator):
                return ArtifactInspection(ArtifactIntegrityState.INVALID, relative_path, size_bytes)
        except (OSError, UnicodeDecodeError, ValueError):
            return ArtifactInspection(ArtifactIntegrityState.INVALID, relative_path)
        return ArtifactInspection(ArtifactIntegrityState.DUPLICATE, relative_path, size_bytes)

    def publish(
        self,
        key: TranscriptArtifactKey,
        title: str,
        content: str,
        *,
        validator: ArtifactValidator,
        is_cancelled: CancellationCheck | None = None,
    ) -> PublicationResult:
        self._validate_key(key)
        cancelled = is_cancelled or _never_cancelled
        if cancelled():
            return PublicationResult(PublicationState.CANCELLED)

        try:
            payload = content.encode("utf-8")
        except UnicodeEncodeError as error:
            raise TranscriptValidationError("A transcrição gerada é inválida.") from error
        if not payload:
            raise TranscriptValidationError("A transcrição vazia não pode ser publicada.")
        if content.startswith("\ufeff"):
            raise TranscriptValidationError("A transcrição deve usar UTF-8 sem BOM.")

        language = sanitize_filename(key.language, fallback="und", max_bytes=48)
        final_directory = self._prepare_authorized_directory(self._transcript_root / language)
        staging_directory = self._prepare_authorized_staging_directory(language)
        temporary: Path | None = None
        owned_path: Path | None = None
        try:
            descriptor, temporary_name = tempfile.mkstemp(
                prefix=f".{self._artifact_digest(key)}.",
                suffix=f".{_FORMAT_EXTENSIONS[key.transcript_format]}.partial",
                dir=staging_directory,
            )
            temporary = Path(temporary_name)
            owned_path = temporary
            with self._lock:
                self._owned_staging.add(temporary)
                with os.fdopen(descriptor, "wb") as stream:
                    stream.write(payload)
                    stream.flush()
                    os.fsync(stream.fileno())

                self._validate_temporary(temporary, validator)
                if cancelled():
                    return PublicationResult(PublicationState.CANCELLED)

                with _PUBLICATION_LOCK:
                    final_path = self._available_path(final_directory, title, key)
                    if cancelled():
                        return PublicationResult(PublicationState.CANCELLED)
                    os.replace(temporary, final_path)
                    temporary = None
                    self._fsync_directory(final_directory)
            relative_path = final_path.relative_to(self._results_root)
            return PublicationResult(PublicationState.PUBLISHED, relative_path, len(payload))
        except TranscriptStorageError:
            raise
        except OSError as error:
            raise TranscriptStorageError("Não foi possível publicar a transcrição.") from error
        finally:
            if temporary is not None:
                with suppress(OSError):
                    temporary.unlink(missing_ok=True)
            with self._lock:
                if owned_path is not None:
                    self._owned_staging.discard(owned_path)

    def cleanup(self) -> None:
        """Remove only disposable staging files created by this adapter instance."""

        with self._lock:
            owned = tuple(self._owned_staging)
            self._owned_staging.clear()
        for path in owned:
            with suppress(OSError):
                path.unlink(missing_ok=True)

    def _authorized_existing_path(self, relative_path: Path) -> Path | None:
        if relative_path.is_absolute() or ".." in relative_path.parts:
            return None
        candidate = self._results_root / relative_path
        try:
            if self._path_uses_symlink(candidate):
                return None
            resolved_root = self._transcript_root.resolve(strict=True)
            resolved = candidate.resolve(strict=True)
        except OSError:
            return None
        if not resolved.is_relative_to(resolved_root):
            return None
        return resolved

    def _prepare_authorized_directory(self, directory: Path) -> Path:
        try:
            self._results_root.mkdir(parents=True, exist_ok=True)
            resolved_results = self._results_root.resolve(strict=True)
            resolved_root = self._create_real_directory(self._transcript_root, resolved_results)
            resolved_directory = self._create_real_directory(directory, resolved_root)
        except OSError as error:
            message = "O destino de transcrições não está disponível."
            raise TranscriptStorageError(message) from error
        root_escaped = not resolved_root.is_relative_to(resolved_results)
        directory_escaped = not resolved_directory.is_relative_to(resolved_root)
        if root_escaped or directory_escaped:
            raise TranscriptStorageError("O destino de transcrições escapou da pasta autorizada.")
        return resolved_directory

    def _prepare_authorized_staging_directory(self, language: str) -> Path:
        directory = self._staging_root / language
        try:
            self._results_root.mkdir(parents=True, exist_ok=True)
            resolved_results = self._results_root.resolve(strict=True)
            resolved_partial = self._create_real_directory(
                self._staging_root.parent, resolved_results
            )
            resolved_staging = self._create_real_directory(self._staging_root, resolved_partial)
            resolved_directory = self._create_real_directory(directory, resolved_staging)
        except OSError as error:
            message = "O staging de transcrições não está disponível."
            raise TranscriptStorageError(message) from error
        staging_escaped = not resolved_staging.is_relative_to(resolved_results)
        directory_escaped = not resolved_directory.is_relative_to(resolved_staging)
        if staging_escaped or directory_escaped:
            raise TranscriptStorageError("O staging de transcrições escapou da pasta autorizada.")
        return resolved_directory

    def _available_path(self, directory: Path, title: str, key: TranscriptArtifactKey) -> Path:
        for collision_index in (None, *range(2, 10_000)):
            filename = build_transcript_filename(
                title=title,
                video_id=key.video_external_id,
                track_type=key.track_type,
                schema_version=key.schema_version,
                extension=_FORMAT_EXTENSIONS[key.transcript_format],
                collision_index=collision_index,
            )
            candidate = directory / filename
            if not os.path.lexists(candidate):
                return candidate
        raise TranscriptStorageError("Não foi possível resolver a colisão do nome da transcrição.")

    @staticmethod
    def _artifact_digest(key: TranscriptArtifactKey) -> str:
        identity = "\0".join(
            (
                key.video_external_id,
                key.artifact_type,
                key.language,
                key.track_type,
                key.transcript_format,
                key.schema_version,
            )
        )
        return hashlib.sha256(identity.encode("utf-8")).hexdigest()[:16]

    @staticmethod
    def _validate_key(key: TranscriptArtifactKey) -> None:
        fields = (
            key.video_external_id,
            key.artifact_type,
            key.language,
            key.track_type,
            key.transcript_format,
            key.schema_version,
        )
        if any(not field.strip() for field in fields):
            raise TranscriptStorageError("A chave do artefato de transcrição está incompleta.")
        if key.artifact_type != "transcript":
            raise TranscriptStorageError("O filesystem aceita somente artefatos de transcrição.")
        if key.transcript_format not in _FORMAT_EXTENSIONS:
            raise TranscriptStorageError("O formato de transcrição não é suportado.")

    @staticmethod
    def _validate_temporary(path: Path, validator: ArtifactValidator) -> None:
        try:
            payload = path.read_bytes()
            content = payload.decode("utf-8")
            valid = FilesystemTranscriptStorage._valid_content(content, validator)
        except (OSError, UnicodeDecodeError, ValueError) as error:
            raise TranscriptValidationError("A transcrição gerada é inválida.") from error
        if not valid:
            raise TranscriptValidationError("A transcrição gerada é inválida.")

    @staticmethod
    def _valid_content(content: str, validator: ArtifactValidator) -> bool:
        return bool(content) and not content.startswith("\ufeff") and validator(content)

    @staticmethod
    def _create_real_directory(directory: Path, authorized_parent: Path) -> Path:
        if os.path.lexists(directory) and directory.is_symlink():
            raise TranscriptStorageError("O destino de transcrições não pode usar symlink.")
        directory.mkdir(exist_ok=True)
        if directory.is_symlink() or not directory.is_dir():
            raise TranscriptStorageError("O destino de transcrições não é um diretório seguro.")
        resolved = directory.resolve(strict=True)
        if not resolved.is_relative_to(authorized_parent):
            raise TranscriptStorageError("O destino de transcrições escapou da pasta autorizada.")
        return resolved

    def _path_uses_symlink(self, candidate: Path) -> bool:
        try:
            relative = candidate.relative_to(self._results_root)
        except ValueError:
            return True
        current = self._results_root
        for part in relative.parts:
            current /= part
            if current.is_symlink():
                return True
        return False

    @staticmethod
    def _fsync_directory(directory: Path) -> None:
        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        try:
            descriptor = os.open(directory, flags)
        except OSError:
            return
        try:
            # Directory fsync is not supported by every target platform/filesystem.
            with suppress(OSError):
                os.fsync(descriptor)
        finally:
            os.close(descriptor)


def _never_cancelled() -> bool:
    return False

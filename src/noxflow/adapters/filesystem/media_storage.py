"""Hardened staging, space checks and atomic publication for M5 media."""

from __future__ import annotations

import errno
import os
import shutil
import tempfile
import threading
from contextlib import suppress
from pathlib import Path
from uuid import uuid4

from noxflow.adapters.filesystem.filename import build_media_filename, sanitize_filename
from noxflow.config.models import AppPaths
from noxflow.domain.media import MediaError, MediaErrorCode
from noxflow.ports.media_storage import (
    CancellationCheck,
    MediaArtifactInspection,
    MediaArtifactKey,
    MediaArtifactType,
    MediaDestination,
    MediaIntegrityState,
    MediaPublicationResult,
    MediaPublicationState,
    MediaSpaceCheck,
    MediaSpaceEstimate,
    MediaStagingArea,
    MediaVerifier,
)

_PUBLICATION_LOCK = threading.RLock()
_IS_WINDOWS = os.name == "nt"


class MediaStorageError(MediaError):
    pass


class FilesystemMediaStorage:
    """Own temporary media and reveal final names only after verification succeeds."""

    def __init__(self, paths: AppPaths) -> None:
        self._results_root = paths.results
        self._staging_root = paths.results / ".partial" / "Media"
        self._lock = threading.RLock()
        self._owned_staging: dict[str, Path] = {}

    def check_space(self, estimate: MediaSpaceEstimate) -> MediaSpaceCheck:
        root = self._prepare_results_root()
        try:
            free_bytes = shutil.disk_usage(root).free
        except OSError as error:
            raise self._storage_error(
                error,
                default_code=MediaErrorCode.DESTINATION_UNAVAILABLE,
                message="Não foi possível consultar o espaço livre no destino.",
            ) from error
        return MediaSpaceCheck(free_bytes, estimate.required_bytes, estimate.exact)

    def require_space(self, estimate: MediaSpaceEstimate) -> MediaSpaceCheck:
        check = self.check_space(estimate)
        if not check.sufficient:
            raise MediaStorageError(
                MediaErrorCode.INSUFFICIENT_SPACE,
                "Não há espaço livre suficiente para preparar e publicar esta mídia.",
                technical_detail=(
                    f"required_bytes={check.required_bytes};free_bytes={check.free_bytes};"
                    f"estimate_exact={check.estimate_exact}"
                ),
            )
        return check

    def checkpoint_space(self, minimum_free_bytes: int) -> int:
        if minimum_free_bytes < 0:
            raise ValueError("minimum_free_bytes cannot be negative")
        root = self._prepare_results_root()
        try:
            free_bytes = shutil.disk_usage(root).free
        except OSError as error:
            raise self._storage_error(
                error,
                default_code=MediaErrorCode.DESTINATION_UNAVAILABLE,
                message="Não foi possível monitorar o espaço livre no destino.",
            ) from error
        if free_bytes < minimum_free_bytes:
            raise MediaStorageError(
                MediaErrorCode.INSUFFICIENT_SPACE,
                "O espaço livre ficou abaixo do limite seguro durante a operação.",
                technical_detail=(
                    f"minimum_free_bytes={minimum_free_bytes};free_bytes={free_bytes}"
                ),
            )
        return free_bytes

    def create_staging(self, key: MediaArtifactKey) -> MediaStagingArea:
        staging_root = self._prepare_staging_root()
        token = f"{key.identity_key[:16]}-{uuid4().hex}"
        try:
            directory = Path(tempfile.mkdtemp(prefix=f"{token}-", dir=staging_root)).resolve(
                strict=True
            )
        except OSError as error:
            raise self._storage_error(
                error,
                default_code=MediaErrorCode.DESTINATION_UNAVAILABLE,
                message="Não foi possível criar o staging de mídia.",
            ) from error
        if directory.is_symlink() or not directory.is_relative_to(staging_root):
            with suppress(OSError):
                directory.rmdir()
            raise MediaStorageError(
                MediaErrorCode.DESTINATION_UNAVAILABLE,
                "O staging de mídia escapou do destino autorizado.",
            )
        with self._lock:
            self._owned_staging[token] = directory
        return MediaStagingArea(token, directory)

    def inspect(
        self,
        relative_path: Path,
        *,
        expected_size: int,
        verifier: MediaVerifier,
    ) -> MediaArtifactInspection:
        path = self._authorized_existing_path(relative_path)
        if path is None or not path.is_file():
            return MediaArtifactInspection(MediaIntegrityState.MISSING, relative_path)
        try:
            size_bytes = path.stat().st_size
            if expected_size <= 0 or size_bytes != expected_size:
                return MediaArtifactInspection(
                    MediaIntegrityState.INVALID, relative_path, size_bytes
                )
            if not verifier(path):
                return MediaArtifactInspection(
                    MediaIntegrityState.INVALID, relative_path, size_bytes
                )
        except (OSError, ValueError, MediaError):
            return MediaArtifactInspection(MediaIntegrityState.INVALID, relative_path)
        return MediaArtifactInspection(MediaIntegrityState.DUPLICATE, relative_path, size_bytes)

    def publish(
        self,
        staging: MediaStagingArea,
        source: Path,
        key: MediaArtifactKey,
        destination: MediaDestination,
        *,
        verifier: MediaVerifier,
        is_cancelled: CancellationCheck | None = None,
    ) -> MediaPublicationResult:
        cancelled = is_cancelled or _never_cancelled
        if destination.video_id != key.video_external_id:
            raise MediaStorageError(
                MediaErrorCode.DESTINATION_UNAVAILABLE,
                "A identidade do destino não corresponde à mídia preparada.",
            )
        owned_directory = self._owned_directory(staging)
        source_path = self._authorized_staged_file(source, owned_directory)
        try:
            if cancelled():
                return MediaPublicationResult(MediaPublicationState.CANCELLED)
            before = source_path.stat()
            if before.st_size <= 0 or not verifier(source_path):
                raise MediaStorageError(
                    MediaErrorCode.MEDIA_INVALID,
                    "A mídia não passou pela verificação de integridade.",
                )
            after = source_path.stat()
            if (
                before.st_ino != after.st_ino
                or before.st_size != after.st_size
                or before.st_mtime_ns != after.st_mtime_ns
            ):
                raise MediaStorageError(
                    MediaErrorCode.MEDIA_INVALID,
                    "A mídia foi alterada durante a verificação de integridade.",
                )
            if cancelled():
                return MediaPublicationResult(MediaPublicationState.CANCELLED)

            final_directory = self._prepare_final_directory(key, destination.channel)
            with _PUBLICATION_LOCK:
                final_path = self._available_path(final_directory, key, destination)
                if cancelled():
                    return MediaPublicationResult(MediaPublicationState.CANCELLED)
                os.replace(source_path, final_path)
                self._fsync_file(final_path)
                self._fsync_directory(final_directory)
            relative = final_path.relative_to(self._results_root.resolve(strict=True))
            return MediaPublicationResult(MediaPublicationState.PUBLISHED, relative, after.st_size)
        except MediaStorageError:
            raise
        except OSError as error:
            raise self._storage_error(
                error,
                default_code=MediaErrorCode.DESTINATION_UNAVAILABLE,
                message="Não foi possível publicar a mídia.",
            ) from error
        finally:
            self.cleanup(staging)

    def cleanup(self, staging: MediaStagingArea | None = None) -> None:
        """Remove only staging directories allocated by this adapter instance."""

        with self._lock:
            if staging is None:
                owned = tuple(self._owned_staging.values())
                self._owned_staging.clear()
            else:
                path = self._owned_staging.pop(staging.token, None)
                owned = () if path is None else (path,)
        for path in owned:
            if path.is_symlink():
                continue
            with suppress(OSError):
                shutil.rmtree(path)

    def _prepare_results_root(self) -> Path:
        try:
            if os.path.lexists(self._results_root) and self._results_root.is_symlink():
                raise OSError(errno.ELOOP, "results root is a symlink")
            self._results_root.mkdir(parents=True, exist_ok=True)
            if self._results_root.is_symlink() or not self._results_root.is_dir():
                raise OSError(errno.ENOTDIR, "results root is not a real directory")
            return self._results_root.resolve(strict=True)
        except OSError as error:
            raise self._storage_error(
                error,
                default_code=MediaErrorCode.DESTINATION_UNAVAILABLE,
                message="O destino de mídia não está disponível.",
            ) from error

    def _prepare_staging_root(self) -> Path:
        results = self._prepare_results_root()
        partial = self._create_real_directory(results / ".partial", results)
        return self._create_real_directory(partial / "Media", partial)

    def _prepare_final_directory(self, key: MediaArtifactKey, channel: str | None) -> Path:
        results = self._prepare_results_root()
        safe_channel = sanitize_filename(channel or "Sem canal", fallback="Sem canal", max_bytes=96)
        channel_directory = self._create_real_directory(results / safe_channel, results)
        category = "Videos" if key.artifact_type is MediaArtifactType.VIDEO else "Audio"
        return self._create_real_directory(channel_directory / category, channel_directory)

    @staticmethod
    def _create_real_directory(directory: Path, authorized_parent: Path) -> Path:
        if os.path.lexists(directory) and directory.is_symlink():
            raise MediaStorageError(
                MediaErrorCode.DESTINATION_UNAVAILABLE,
                "O destino de mídia não pode usar symlink.",
            )
        try:
            directory.mkdir(exist_ok=True)
            resolved = directory.resolve(strict=True)
        except OSError as error:
            raise FilesystemMediaStorage._storage_error(
                error,
                default_code=MediaErrorCode.DESTINATION_UNAVAILABLE,
                message="O destino de mídia não está disponível.",
            ) from error
        if (
            directory.is_symlink()
            or not directory.is_dir()
            or not resolved.is_relative_to(authorized_parent)
        ):
            raise MediaStorageError(
                MediaErrorCode.DESTINATION_UNAVAILABLE,
                "O destino de mídia escapou da pasta autorizada.",
            )
        return resolved

    def _owned_directory(self, staging: MediaStagingArea) -> Path:
        with self._lock:
            owned = self._owned_staging.get(staging.token)
        if owned is None or owned != staging.directory:
            raise MediaStorageError(
                MediaErrorCode.DESTINATION_UNAVAILABLE,
                "O staging de mídia não pertence a esta operação.",
            )
        return owned

    @staticmethod
    def _authorized_staged_file(source: Path, owned_directory: Path) -> Path:
        try:
            resolved = source.resolve(strict=True)
        except OSError as error:
            raise MediaStorageError(
                MediaErrorCode.MEDIA_INVALID,
                "O arquivo de mídia preparado não existe.",
            ) from error
        try:
            relative = source.relative_to(owned_directory)
        except ValueError:
            relative = Path("..")
        current = owned_directory
        uses_symlink = False
        for part in relative.parts:
            current /= part
            if current.is_symlink():
                uses_symlink = True
                break
        if uses_symlink or not resolved.is_file() or not resolved.is_relative_to(owned_directory):
            raise MediaStorageError(
                MediaErrorCode.DESTINATION_UNAVAILABLE,
                "O arquivo de mídia escapou do staging autorizado.",
            )
        return resolved

    def _authorized_existing_path(self, relative_path: Path) -> Path | None:
        if relative_path.is_absolute() or ".." in relative_path.parts:
            return None
        results = self._prepare_results_root()
        if relative_path.parts and relative_path.parts[0] == ".partial":
            return None
        candidate = results / relative_path
        try:
            current = results
            for part in relative_path.parts:
                current /= part
                if current.is_symlink():
                    return None
            resolved = candidate.resolve(strict=True)
        except OSError:
            return None
        return resolved if resolved.is_relative_to(results) else None

    @staticmethod
    def _available_path(
        directory: Path, key: MediaArtifactKey, destination: MediaDestination
    ) -> Path:
        for collision_index in (None, *range(2, 10_000)):
            filename = build_media_filename(
                title=destination.title,
                video_id=destination.video_id,
                extension=key.target_container,
                upload_date=destination.upload_date,
                collision_index=collision_index,
            )
            candidate = directory / filename
            if not os.path.lexists(candidate):
                return candidate
        raise MediaStorageError(
            MediaErrorCode.DESTINATION_UNAVAILABLE,
            "Não foi possível resolver a colisão do nome da mídia.",
        )

    @staticmethod
    def _storage_error(
        error: OSError, *, default_code: MediaErrorCode, message: str
    ) -> MediaStorageError:
        if error.errno in {errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC)}:
            return MediaStorageError(
                MediaErrorCode.DISK_FULL,
                "O disco ficou sem espaço durante a operação de mídia.",
                technical_detail=type(error).__name__,
            )
        if error.errno in {errno.EACCES, errno.EPERM}:
            return MediaStorageError(
                MediaErrorCode.PERMISSION_DENIED,
                "Sem permissão para acessar o destino de mídia.",
                technical_detail=type(error).__name__,
            )
        return MediaStorageError(default_code, message, technical_detail=type(error).__name__)

    @staticmethod
    def _fsync_file(path: Path) -> None:
        flags = os.O_RDWR if _IS_WINDOWS else os.O_RDONLY
        descriptor = os.open(path, flags)
        try:
            os.fsync(descriptor)
        finally:
            os.close(descriptor)

    @staticmethod
    def _fsync_directory(directory: Path) -> None:
        if _IS_WINDOWS:
            return

        flags = os.O_RDONLY | getattr(os, "O_DIRECTORY", 0)
        try:
            descriptor = os.open(directory, flags)
        except OSError as error:
            if error.errno in _UNSUPPORTED_DIRECTORY_FSYNC_ERRORS:
                return
            raise
        try:
            try:
                os.fsync(descriptor)
            except OSError as error:
                if error.errno not in _UNSUPPORTED_DIRECTORY_FSYNC_ERRORS:
                    raise
        finally:
            os.close(descriptor)


def _never_cancelled() -> bool:
    return False


_UNSUPPORTED_DIRECTORY_FSYNC_ERRORS = frozenset(
    {
        errno.EINVAL,
        getattr(errno, "ENOTSUP", errno.EINVAL),
        getattr(errno, "EOPNOTSUPP", errno.EINVAL),
    }
)

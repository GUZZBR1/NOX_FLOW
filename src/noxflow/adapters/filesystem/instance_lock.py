from __future__ import annotations

import errno
import os
import sys
from pathlib import Path
from typing import BinaryIO

from noxflow.domain.errors import NoxFlowError


class InstanceAlreadyRunningError(NoxFlowError):
    """Raised when another NoxFlow process owns the same data directory."""


class InstanceLock:
    """Process-scoped, non-blocking exclusive lock backed by a local file."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._file: BinaryIO | None = None

    def acquire(self) -> None:
        if self._file is not None:
            return
        self._path.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(self._path, os.O_RDWR | os.O_CREAT, 0o600)
        file = os.fdopen(descriptor, "r+b", buffering=0)
        try:
            if os.fstat(descriptor).st_size == 0:
                file.write(b"\0")
            file.seek(0)
            _lock(file)
        except OSError as error:
            file.close()
            if error.errno in _LOCK_CONTENTION_ERRORS:
                raise InstanceAlreadyRunningError(
                    "Outra instância do NoxFlow já está usando estes dados."
                ) from error
            raise
        self._file = file

    def release(self) -> None:
        file = self._file
        if file is None:
            return
        self._file = None
        try:
            file.seek(0)
            _unlock(file)
        finally:
            file.close()


if sys.platform == "win32":
    import msvcrt

    def _lock(file: BinaryIO) -> None:
        msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)

    def _unlock(file: BinaryIO) -> None:
        msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)

else:
    import fcntl

    def _lock(file: BinaryIO) -> None:
        fcntl.flock(file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)

    def _unlock(file: BinaryIO) -> None:
        fcntl.flock(file.fileno(), fcntl.LOCK_UN)


_LOCK_CONTENTION_ERRORS = frozenset(
    {errno.EACCES, errno.EAGAIN, getattr(errno, "EDEADLK", errno.EACCES)}
)

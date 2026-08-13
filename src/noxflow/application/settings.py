"""Validated persistence boundary for user-facing settings."""

from __future__ import annotations

import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from noxflow.config.models import AppConfig
from noxflow.domain.errors import ConfigurationError
from noxflow.ports.foundation import ConfigurationStore


@dataclass(slots=True)
class SettingsService:
    store: ConfigurationStore
    config_path: Path
    default_destination: Path
    apply_concurrency: Callable[[int], None] | None = None

    def load(self) -> AppConfig:
        return self.store.load(self.config_path)

    def effective_destination(self, config: AppConfig) -> Path:
        return config.effective_destination(self.default_destination)

    def save(self, config: AppConfig) -> AppConfig:
        destination = self.effective_destination(config)
        validate_destination(destination, create=True)
        self.store.save(self.config_path, config)
        if self.apply_concurrency is not None:
            self.apply_concurrency(config.queue_concurrency)
        return config


def validate_destination(path: Path, *, create: bool) -> Path:
    """Return a resolved writable directory, optionally creating it.

    The write probe is created exclusively inside the selected directory and is
    removed before returning. It avoids relying on permission bits alone.
    """

    if not isinstance(path, Path) or not str(path).strip():
        raise ConfigurationError("Escolha uma pasta de destino válida.")
    try:
        if path.exists() and not path.is_dir():
            raise ConfigurationError("O destino selecionado não é uma pasta.")
        if not path.exists():
            if not create:
                raise ConfigurationError("A pasta de destino não existe.")
            path.mkdir(parents=True, exist_ok=True)
        resolved = path.resolve(strict=True)
        descriptor, probe_name = tempfile.mkstemp(prefix=".noxflow-write-", dir=resolved)
        try:
            os.close(descriptor)
        finally:
            Path(probe_name).unlink(missing_ok=True)
        return resolved
    except ConfigurationError:
        raise
    except OSError as error:
        raise ConfigurationError(
            "A pasta de destino não pode ser criada ou não permite gravação."
        ) from error

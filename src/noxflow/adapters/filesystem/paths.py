from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QStandardPaths

from noxflow.config.models import AppPaths
from noxflow.domain.errors import ConfigurationError


class QtPathProvider:
    def resolve(self) -> AppPaths:
        data = self._standard(QStandardPaths.StandardLocation.AppLocalDataLocation, "dados")
        config = self._standard(QStandardPaths.StandardLocation.AppConfigLocation, "configuração")
        cache = self._standard(QStandardPaths.StandardLocation.CacheLocation, "cache")
        temporary = self._standard(QStandardPaths.StandardLocation.TempLocation, "temporários")
        downloads = self._standard(QStandardPaths.StandardLocation.DownloadLocation, "downloads")
        paths = AppPaths(
            data=data,
            config=config,
            logs=data / "logs",
            cache=cache,
            temporary=temporary / "NoxFlow",
            database=data / "noxflow.sqlite3",
            results=downloads / "NoxFlow",
        )
        ensure_directories(paths)
        return paths

    @staticmethod
    def _standard(location: QStandardPaths.StandardLocation, label: str) -> Path:
        value = QStandardPaths.writableLocation(location)
        if not value:
            raise ConfigurationError(f"O diretório de {label} não está disponível.")
        return Path(value)


class FixedPathProvider:
    def __init__(self, root: Path) -> None:
        self._root = root

    def resolve(self) -> AppPaths:
        paths = AppPaths(
            data=self._root / "dados",
            config=self._root / "configuração",
            logs=self._root / "logs",
            cache=self._root / "cache",
            temporary=self._root / "temporário",
            database=self._root / "dados" / "banco com espaço.sqlite3",
            results=self._root / "resultados",
        )
        ensure_directories(paths)
        return paths


def ensure_directories(paths: AppPaths) -> None:
    try:
        for directory in paths.directories():
            directory.mkdir(parents=True, exist_ok=True)
        paths.database.parent.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise ConfigurationError("Não foi possível preparar os diretórios do NoxFlow.") from error

"""Composição headless do módulo de música para agentes de IA. Não cria janela nem exige GUI.

Usa a mesma pasta de dados e o mesmo banco SQLite da aplicação desktop, então downloads feitos
pela IA são reconhecidos como duplicados. Os arquivos vão para `DEFAULT_AI_RESULTS`, um destino
fixo que não depende do `destination` do `config.json` do GUI. Diferente do GUI, não toma o lock
de instância: a IA pode trabalhar com a janela aberta. O trade-off está em `docs/modulo_ia.md`.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QCoreApplication

from noxflow import __version__
from noxflow.adapters.database.gateway import SqliteDatabaseGateway
from noxflow.adapters.filesystem.config_store import JsonConfigurationStore
from noxflow.adapters.filesystem.logging import configure_logging
from noxflow.adapters.filesystem.media_storage import FilesystemMediaStorage
from noxflow.adapters.filesystem.paths import QtPathProvider
from noxflow.adapters.media.ffmpeg import FFmpegMediaProcessor
from noxflow.adapters.media.ytdlp_media import YtDlpMediaDownloader
from noxflow.adapters.media.ytdlp_music_search import YtDlpMusicSearch
from noxflow.adapters.media.ytdlp_payload_cache import YtDlpPayloadCache
from noxflow.adapters.media.ytdlp_video import YtDlpVideoAnalyzer
from noxflow.application.media import MediaService
from noxflow.application.music import MusicService
from noxflow.ports.foundation import PathProvider

# Destino padrão dos downloads feitos pela IA. Só muda quando o usuário pedir explicitamente:
# nenhuma ferramenta MCP nem comando da CLI aceita outro destino, e o config.json do GUI é ignorado.
DEFAULT_AI_RESULTS = Path.home() / "Music" / "NoxFlow"


@dataclass(slots=True)
class MusicRuntime:
    service: MusicService
    results_root: Path
    data_root: Path
    _database: SqliteDatabaseGateway

    def close(self) -> None:
        self._database.close()


def build_music_runtime(path_provider: PathProvider | None = None) -> MusicRuntime:
    if path_provider is None:
        # Same identity as the GUI, so QStandardPaths resolves the very same data folder.
        QCoreApplication.setOrganizationName("NoxFlow")
        QCoreApplication.setApplicationName("NoxFlow")
        QCoreApplication.setApplicationVersion(__version__)
    base_paths = (path_provider or QtPathProvider()).resolve()
    config = JsonConfigurationStore().load(base_paths.config / "config.json")
    results = DEFAULT_AI_RESULTS if path_provider is None else base_paths.results
    paths = base_paths.with_results(results)
    configure_logging(paths.logs, config.log_level.value)
    database = SqliteDatabaseGateway(paths.database)
    try:
        database.migrate()
    except Exception:
        database.close()
        raise

    # Shared by the analyzer and the media downloader so a URL download reads the video's
    # metadata once instead of spawning yt-dlp for title/channel and again for formats.
    payload_cache = YtDlpPayloadCache()

    def media_factory() -> MediaService:
        return MediaService(
            YtDlpMediaDownloader(payload_cache=payload_cache),
            FFmpegMediaProcessor(),
            FilesystemMediaStorage(paths),
            database,
        )

    service = MusicService(
        YtDlpMusicSearch(),
        media_factory,
        register_video=lambda video_id, title: database.upsert_video(
            external_id=video_id,
            title=title,
        ),
        analyzer_factory=lambda: YtDlpVideoAnalyzer(payload_cache=payload_cache),
    )
    return MusicRuntime(
        service=service,
        results_root=paths.results,
        data_root=paths.data,
        _database=database,
    )

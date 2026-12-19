"""Casos de uso do módulo de música: busca ranqueada e MP3 verificado pelo pipeline M5.

O serviço não conhece yt-dlp, FFmpeg, SQLite ou caminhos concretos. Cada tentativa usa um
`MediaService` novo, criado pela fábrica injetada, para que nenhum estado de adaptador vaze entre
pedidos. Falhas específicas de um vídeo passam ao próximo candidato; falhas do ambiente param o
pedido, porque trocar de vídeo não as resolve.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from noxflow.application.media import MediaResult, MediaResultState, MediaService
from noxflow.domain.errors import ValidationError
from noxflow.domain.media import MediaError, MediaErrorCode, MediaMetadata, MP3Bitrate, MP3Profile
from noxflow.domain.music import (
    MAX_ATTEMPTS,
    MAX_SEARCH_RESULTS,
    RankedSong,
    SongCandidate,
    normalize_query,
    rank_song_candidates,
)
from noxflow.domain.source_url import SourceKind, resolve
from noxflow.domain.video import VideoUrl
from noxflow.ports.music_search import MusicSearchPort
from noxflow.ports.video import VideoAnalysisPort

MAX_URL_CHARS = 2048

# Errors caused by this particular video or its streams. Another candidate may still work.
_CANDIDATE_ERRORS = frozenset(
    {
        MediaErrorCode.FORMAT_UNAVAILABLE,
        MediaErrorCode.QUALITY_UNAVAILABLE,
        MediaErrorCode.NO_AUDIO_STREAM,
        MediaErrorCode.DOWNLOAD_FAILED,
        MediaErrorCode.NETWORK_ERROR,
        MediaErrorCode.MEDIA_INVALID,
        MediaErrorCode.DURATION_MISMATCH,
        MediaErrorCode.FFMPEG_FAILED,
        MediaErrorCode.METADATA_FAILED,
    }
)


class SongStatus(StrEnum):
    COMPLETED = "completed"
    DUPLICATE = "duplicate"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class SongRequest:
    """Exactly one of ``query`` or ``url`` identifies the song."""

    query: str | None = None
    url: str | None = None
    bitrate: MP3Bitrate = MP3Bitrate.KBPS_320
    attempts: int = 3

    def __post_init__(self) -> None:
        if self.query is None and self.url is None:
            raise ValidationError("Informe o nome da música ou a URL do vídeo.")
        if self.query is not None and self.url is not None:
            raise ValidationError("Informe somente o nome da música ou somente a URL, não os dois.")
        if self.query is not None:
            object.__setattr__(self, "query", normalize_query(self.query))
        if self.url is not None:
            stripped = self.url.strip() if isinstance(self.url, str) else ""
            if not stripped or len(stripped) > MAX_URL_CHARS:
                raise ValidationError("URL inválida.")
            object.__setattr__(self, "url", stripped)
        if not isinstance(self.bitrate, MP3Bitrate):
            raise ValidationError("bitrate MP3 inválido.")
        if isinstance(self.attempts, bool) or not 1 <= self.attempts <= MAX_ATTEMPTS:
            raise ValidationError(f"tentativas devem estar entre 1 e {MAX_ATTEMPTS}.")


@dataclass(frozen=True, slots=True)
class SongAttempt:
    video_id: str
    title: str
    error_code: str | None
    message: str
    technical_detail: str | None = None


@dataclass(frozen=True, slots=True)
class SongDownloadResult:
    status: SongStatus
    message: str
    video_id: str | None = None
    title: str | None = None
    channel: str | None = None
    duration_seconds: float | None = None
    source_url: str | None = None
    relative_path: Path | None = None
    bitrate_kbps: int | None = None
    score: int | None = None
    reasons: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    attempts: tuple[SongAttempt, ...] = ()


class MusicService:
    def __init__(
        self,
        search: MusicSearchPort,
        media_factory: Callable[[], MediaService],
        *,
        register_video: Callable[[str, str], object],
        analyzer_factory: Callable[[], VideoAnalysisPort],
    ) -> None:
        self._search = search
        self._media_factory = media_factory
        self._register_video = register_video
        self._analyzer_factory = analyzer_factory
        self._lock = threading.Lock()
        self._calls: set[threading.Event] = set()
        self._active_media: set[MediaService] = set()
        self._song_locks: dict[tuple[str, int], threading.Lock] = {}

    def search(self, query: str, *, limit: int = 5) -> tuple[RankedSong, ...]:
        if isinstance(limit, bool) or not 1 <= limit <= MAX_SEARCH_RESULTS:
            raise ValidationError(f"limite deve estar entre 1 e {MAX_SEARCH_RESULTS}.")
        text = normalize_query(query)
        candidates: tuple[SongCandidate, ...] = self._search.search(text, limit=limit)
        return rank_song_candidates(text, candidates)[:limit]

    def cancel(self) -> None:
        """Cancel every download in flight. Calls that start later are not affected."""

        with self._lock:
            tokens = tuple(self._calls)
            media = tuple(self._active_media)
        for token in tokens:
            token.set()
        for active in media:
            active.cancel()

    def download(self, request: SongRequest) -> SongDownloadResult:
        cancelled = threading.Event()
        with self._lock:
            self._calls.add(cancelled)
        try:
            return self._download(request, cancelled)
        finally:
            with self._lock:
                self._calls.discard(cancelled)

    def _download(self, request: SongRequest, cancelled: threading.Event) -> SongDownloadResult:
        if request.url is not None:
            return self._download_url(request.url, request.bitrate, cancelled)
        if request.query is None:
            raise ValidationError("Informe o nome da música.")
        ranked = self.search(
            request.query,
            limit=min(MAX_SEARCH_RESULTS, request.attempts + 4),
        )
        if not ranked:
            return SongDownloadResult(
                SongStatus.FAILED, "Nenhum resultado encontrado para a busca."
            )
        attempts: list[SongAttempt] = []
        for song in ranked[: request.attempts]:
            metadata = _metadata_for_candidate(song.candidate)
            result = self._attempt(
                metadata,
                request.bitrate,
                cancelled,
                score=song.score,
                reasons=song.reasons,
                attempts=attempts,
            )
            if result is not None:
                return result
        return SongDownloadResult(
            SongStatus.FAILED,
            "Nenhum dos candidatos pôde ser baixado.",
            attempts=tuple(attempts),
        )

    def _download_url(
        self,
        url: str,
        bitrate: MP3Bitrate,
        cancelled: threading.Event,
    ) -> SongDownloadResult:
        resolution = resolve(url)
        source = resolution.source
        if source.kind is not SourceKind.VIDEO:
            raise ValidationError("Informe a URL de um vídeo do YouTube, não de playlist ou canal.")
        analyzer = self._analyzer_factory()
        analyzer.prepare()
        info = analyzer.extract(VideoUrl(source.external_id, provided=url))
        metadata = MediaMetadata(
            video_id=info.video_id,
            title=info.title,
            channel=info.channel,
            duration_seconds=info.duration_seconds,
            source_url=f"https://www.youtube.com/watch?v={info.video_id}",
        )
        attempts: list[SongAttempt] = []
        result = self._attempt(
            metadata,
            bitrate,
            cancelled,
            score=None,
            reasons=(),
            attempts=attempts,
        )
        if result is not None:
            return result
        return SongDownloadResult(
            SongStatus.FAILED,
            "O vídeo não pôde ser baixado.",
            attempts=tuple(attempts),
        )

    def _attempt(
        self,
        metadata: MediaMetadata,
        bitrate: MP3Bitrate,
        cancelled: threading.Event,
        *,
        score: int | None,
        reasons: tuple[str, ...],
        attempts: list[SongAttempt],
    ) -> SongDownloadResult | None:
        """Return a final result, or ``None`` when the caller should try the next candidate."""

        try:
            media_result = self._generate(metadata, bitrate, cancelled)
        except MediaError as error:
            return self._handle_error(
                metadata,
                error.code,
                error.user_message,
                attempts,
                technical_detail=error.technical_detail,
            )
        if media_result.state is MediaResultState.FAILED:
            failure = media_result.error
            code = failure.code if failure is not None else MediaErrorCode.DOWNLOAD_FAILED
            message = failure.user_message if failure is not None else "O MP3 não pôde ser gerado."
            return self._handle_error(
                metadata,
                code,
                message,
                attempts,
                technical_detail=failure.technical_detail if failure is not None else None,
            )
        if media_result.state is MediaResultState.CANCELLED:
            return _result(
                SongStatus.CANCELLED,
                "Download cancelado.",
                metadata,
                attempts=attempts,
            )
        return _success(metadata, bitrate, media_result, score, reasons, attempts)

    def _handle_error(
        self,
        metadata: MediaMetadata,
        code: MediaErrorCode,
        message: str,
        attempts: list[SongAttempt],
        *,
        technical_detail: str | None = None,
    ) -> SongDownloadResult | None:
        attempts.append(
            SongAttempt(
                video_id=metadata.video_id,
                title=metadata.title,
                error_code=code.value,
                message=message,
                technical_detail=technical_detail,
            )
        )
        if code is MediaErrorCode.CANCELLED:
            return _result(SongStatus.CANCELLED, "Download cancelado.", metadata, attempts=attempts)
        if code in _CANDIDATE_ERRORS:
            return None
        return _result(SongStatus.FAILED, message, metadata, attempts=attempts)

    def _generate(
        self,
        metadata: MediaMetadata,
        bitrate: MP3Bitrate,
        cancelled: threading.Event,
    ) -> MediaResult:
        self._register_video(metadata.video_id, metadata.title)
        with self._song_lock(metadata.video_id, bitrate):
            # A second request for the same song waits here and then finds the verified file
            # through the normal duplicate check, instead of downloading it twice.
            media = self._media_factory()
            media.prepare()
            with self._lock:
                self._active_media.add(media)
            try:
                if cancelled.is_set():
                    raise MediaError(MediaErrorCode.CANCELLED, "Operação cancelada.")
                return media.generate_mp3(
                    metadata,
                    MP3Profile(bitrate=bitrate, embed_metadata=True, embed_thumbnail=True),
                    is_cancelled=cancelled.is_set,
                )
            finally:
                with self._lock:
                    self._active_media.discard(media)

    def _song_lock(self, video_id: str, bitrate: MP3Bitrate) -> threading.Lock:
        with self._lock:
            return self._song_locks.setdefault((video_id, int(bitrate)), threading.Lock())


def _metadata_for_candidate(candidate: SongCandidate) -> MediaMetadata:
    return MediaMetadata(
        video_id=candidate.video_id,
        title=candidate.title,
        channel=candidate.channel,
        duration_seconds=candidate.duration_seconds,
        source_url=candidate.watch_url,
    )


def _success(
    metadata: MediaMetadata,
    bitrate: MP3Bitrate,
    media_result: MediaResult,
    score: int | None,
    reasons: tuple[str, ...],
    attempts: list[SongAttempt],
) -> SongDownloadResult:
    if media_result.relative_path is None:
        return _result(
            SongStatus.FAILED,
            "O MP3 não possui caminho publicado.",
            metadata,
            attempts=attempts,
        )
    duplicate = media_result.state is MediaResultState.DUPLICATE
    status = SongStatus.DUPLICATE if duplicate else SongStatus.COMPLETED
    message = (
        "Esta música já estava baixada com a mesma qualidade; nenhum download foi feito."
        if duplicate
        else "Música baixada e verificada."
    )
    return SongDownloadResult(
        status=status,
        message=message,
        video_id=metadata.video_id,
        title=metadata.title,
        channel=metadata.channel,
        duration_seconds=metadata.duration_seconds,
        source_url=metadata.source_url,
        relative_path=media_result.relative_path,
        bitrate_kbps=int(bitrate),
        score=score,
        reasons=reasons,
        warnings=media_result.warnings,
        attempts=tuple(attempts),
    )


def _result(
    status: SongStatus,
    message: str,
    metadata: MediaMetadata,
    *,
    attempts: list[SongAttempt],
) -> SongDownloadResult:
    return SongDownloadResult(
        status=status,
        message=message,
        video_id=metadata.video_id,
        title=metadata.title,
        channel=metadata.channel,
        duration_seconds=metadata.duration_seconds,
        source_url=metadata.source_url,
        attempts=tuple(attempts),
    )

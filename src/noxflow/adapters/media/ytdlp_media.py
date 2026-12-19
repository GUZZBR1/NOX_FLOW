"""Hardened yt-dlp adapter for lazy format discovery and exact stream downloads."""

from __future__ import annotations

import errno
import json
import os
import re
import signal
import subprocess
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from noxflow.adapters.media.owned_subprocess import (
    release_owned_process,
    signal_owned_process_tree,
    spawn_owned_process,
)
from noxflow.adapters.media.ytdlp_command import ytdlp_command
from noxflow.adapters.media.ytdlp_payload_cache import YtDlpPayloadCache
from noxflow.domain.errors import ValidationError
from noxflow.domain.media import MediaError, MediaErrorCode, MediaFormat, VideoOutputPlan
from noxflow.domain.sanitization import sanitize_technical_text
from noxflow.ports.media_download import DownloadedMediaStreams, DownloadProgress

MAX_METADATA_BYTES = 8 * 1024 * 1024
MAX_DOWNLOAD_OUTPUT_BYTES = 1024 * 1024
MAX_STDERR_BYTES = 16 * 1024
_PROCESS_POLL_SECONDS = 0.05
_KILL_GRACE_SECONDS = 0.25
_FORMAT_ID = re.compile(r"^[A-Za-z0-9._-]{1,128}$", re.ASCII)
_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$", re.ASCII)
_PROGRESS_PREFIX = "noxflow-progress:"
_PROGRESS_TEMPLATE = (
    "download:"
    + _PROGRESS_PREFIX
    + "%(info.format_id)s|%(progress.downloaded_bytes)s|%(progress.total_bytes)s|"
    + "%(progress.total_bytes_estimate)s|%(progress.speed)s|%(progress.eta)s"
)
_FORCE_KILL_SIGNAL = int(getattr(signal, "SIGKILL", 9))


class YtDlpMediaDownloader:
    """Expose only normalized formats and exact, unprocessed staging files."""

    def __init__(
        self,
        *,
        timeout_seconds: float = 3600.0,
        socket_timeout_seconds: int = 30,
        payload_cache: YtDlpPayloadCache | None = None,
    ) -> None:
        if timeout_seconds <= 0 or socket_timeout_seconds <= 0:
            raise ValueError("timeouts devem ser positivos")
        self.timeout_seconds = timeout_seconds
        self.socket_timeout_seconds = socket_timeout_seconds
        self._payload_cache = payload_cache
        self._process: subprocess.Popen[bytes] | None = None
        self._cancelled = threading.Event()
        self._lock = threading.Lock()

    def prepare(self) -> None:
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                raise MediaError(
                    MediaErrorCode.DOWNLOAD_FAILED,
                    "Já existe uma operação de mídia em andamento.",
                )
            self._process = None
            self._cancelled.clear()

    def cancel(self) -> None:
        self._cancelled.set()
        with self._lock:
            process = self._process
        if process is not None:
            _signal_process_tree(process, signal.SIGTERM)
            timer = threading.Timer(_KILL_GRACE_SECONDS, _kill_and_reap, args=(process,))
            timer.name = "noxflow-ytdlp-media-cancel"
            timer.daemon = True
            timer.start()

    def discover_formats(self, video_id: str) -> tuple[MediaFormat, ...]:
        _validate_video_id(video_id)
        # The URL path already fetched this video's metadata moments ago; reuse it when available.
        payload: object = (
            self._payload_cache.take(video_id) if self._payload_cache is not None else None
        )
        if payload is None:
            stdout = self._run(
                [
                    *_base_args(self.socket_timeout_seconds),
                    "--dump-single-json",
                    _video_url(video_id),
                ],
                max_stdout=MAX_METADATA_BYTES,
            )
            payload = _decode_metadata(stdout)
        if not isinstance(payload, dict) or payload.get("id") != video_id:
            raise MediaError(
                MediaErrorCode.DOWNLOAD_FAILED,
                "A descoberta de formatos retornou dados inválidos.",
            )
        if payload.get("is_live") is True or payload.get("live_status") == "is_live":
            raise MediaError(
                MediaErrorCode.FORMAT_UNAVAILABLE,
                "Lives em andamento não são suportadas.",
            )
        raw_formats = payload.get("formats")
        if not isinstance(raw_formats, list):
            raise MediaError(
                MediaErrorCode.FORMAT_UNAVAILABLE,
                "Nenhum formato de mídia está disponível para este vídeo.",
            )
        candidates: list[MediaFormat] = []
        for raw in raw_formats:
            media_format = _normalize_format(raw)
            if media_format is not None:
                candidates.append(media_format)
        normalized: dict[str, MediaFormat] = {}
        for media_format in sorted(candidates, key=_format_sort_key):
            previous = normalized.setdefault(media_format.format_id, media_format)
            if previous != media_format:
                raise MediaError(
                    MediaErrorCode.FORMAT_UNAVAILABLE,
                    "O yt-dlp retornou identificadores de formato ambíguos.",
                )
        if not normalized:
            raise MediaError(
                MediaErrorCode.FORMAT_UNAVAILABLE,
                "Nenhum formato de mídia suportado está disponível para este vídeo.",
            )
        return tuple(normalized[key] for key in sorted(normalized, key=_natural_key))

    def download_video_streams(
        self,
        video_id: str,
        plan: VideoOutputPlan,
        staging_directory: Path,
        *,
        is_cancelled: Callable[[], bool],
        on_progress: Callable[[DownloadProgress], None] | None = None,
    ) -> DownloadedMediaStreams:
        _validate_video_id(video_id)
        format_ids = _plan_format_ids(plan)
        produced = self._download_exact_formats(
            video_id,
            format_ids,
            staging_directory,
            is_cancelled=is_cancelled,
            on_progress=on_progress,
        )
        video_path = produced[plan.video_format_id]
        audio_path = (
            produced.get(plan.audio_format_id) if plan.audio_format_id is not None else None
        )
        return DownloadedMediaStreams(video_path=video_path, audio_path=audio_path)

    def download_audio_stream(
        self,
        video_id: str,
        format_id: str,
        staging_directory: Path,
        *,
        is_cancelled: Callable[[], bool],
        on_progress: Callable[[DownloadProgress], None] | None = None,
    ) -> Path:
        """Download one planner-selected audio source without downloading video."""
        _validate_video_id(video_id)
        if not _FORMAT_ID.fullmatch(format_id):
            raise MediaError(MediaErrorCode.FORMAT_UNAVAILABLE, "Formato de áudio inválido.")
        produced = self._download_exact_formats(
            video_id,
            (format_id,),
            staging_directory,
            is_cancelled=is_cancelled,
            on_progress=on_progress,
        )
        return produced[format_id]

    def download_thumbnail(
        self,
        video_id: str,
        staging_directory: Path,
        *,
        is_cancelled: Callable[[], bool],
    ) -> Path:
        """Obtain one thumbnail on demand without downloading media streams."""

        _validate_video_id(video_id)
        staging = _prepare_staging(staging_directory)
        if is_cancelled() or self._cancelled.is_set():
            raise MediaError(MediaErrorCode.CANCELLED, "Operação cancelada.")
        if any(staging.glob(f"{video_id}.thumb.*")):
            raise MediaError(
                MediaErrorCode.DESTINATION_UNAVAILABLE,
                "O staging já contém miniatura para este vídeo.",
            )
        for template in _THUMBNAIL_URLS:
            if is_cancelled() or self._cancelled.is_set():
                raise MediaError(MediaErrorCode.CANCELLED, "Operação cancelada.")
            try:
                data = _fetch_thumbnail(template.format(video_id=video_id))
            except OSError:
                continue
            if data is None or not data.startswith(_JPEG_MAGIC):
                continue
            target = staging / f"{video_id}.thumb.jpg"
            with target.open("xb") as handle:
                handle.write(data)
            return target.resolve(strict=True)
        raise MediaError(
            MediaErrorCode.THUMBNAIL_FAILED,
            "Não foi possível obter a miniatura deste vídeo.",
        )

    def _download_exact_formats(
        self,
        video_id: str,
        format_ids: tuple[str, ...],
        staging_directory: Path,
        *,
        is_cancelled: Callable[[], bool],
        on_progress: Callable[[DownloadProgress], None] | None,
    ) -> dict[str, Path]:
        staging = _prepare_staging(staging_directory)
        if is_cancelled() or self._cancelled.is_set():
            raise MediaError(MediaErrorCode.CANCELLED, "Operação cancelada.")
        selector = ",".join(format_ids)
        if any(staging.glob(f"{video_id}.*")):
            raise MediaError(
                MediaErrorCode.DESTINATION_UNAVAILABLE,
                "O staging já contém arquivos para este vídeo.",
            )
        output_template = str(staging / "%(id)s.%(format_id)s.%(ext)s")
        args = [
            *_base_args(self.socket_timeout_seconds, skip_download=False),
            "--format",
            selector,
            "--output",
            output_template,
            "--no-overwrites",
            "--no-post-overwrites",
            "--newline",
            "--progress",
            "--progress-template",
            _PROGRESS_TEMPLATE,
            _video_url(video_id),
        ]
        self._run(
            args,
            max_stdout=MAX_DOWNLOAD_OUTPUT_BYTES,
            is_cancelled=is_cancelled,
            on_progress=on_progress,
            progress_format_ids=format_ids,
        )
        if is_cancelled() or self._cancelled.is_set():
            raise MediaError(MediaErrorCode.CANCELLED, "Operação cancelada.")
        return {
            format_id: _find_exact_download(staging, video_id, format_id)
            for format_id in format_ids
        }

    def _run(
        self,
        args: list[str],
        *,
        max_stdout: int,
        is_cancelled: Callable[[], bool] | None = None,
        on_progress: Callable[[DownloadProgress], None] | None = None,
        progress_format_ids: tuple[str, ...] = (),
    ) -> bytes:
        try:
            process = spawn_owned_process(args)
        except FileNotFoundError as exc:
            raise MediaError(
                MediaErrorCode.DOWNLOAD_FAILED,
                "O yt-dlp não está disponível nesta instalação.",
            ) from exc
        except OSError as exc:
            if exc.errno == errno.ENOSPC:
                raise MediaError(
                    MediaErrorCode.DISK_FULL,
                    "O espaço em disco terminou durante o download.",
                ) from exc
            raise MediaError(
                MediaErrorCode.DOWNLOAD_FAILED,
                "Não foi possível iniciar o yt-dlp.",
                technical_detail=sanitize_technical_text(str(exc)),
            ) from exc
        with self._lock:
            self._process = process
        try:
            stdout, stderr, exceeded = self._capture(
                process,
                max_stdout=max_stdout,
                is_cancelled=is_cancelled,
                on_progress=on_progress,
                progress_format_ids=progress_format_ids,
            )
        finally:
            with self._lock:
                if self._process is process:
                    self._process = None
            release_owned_process(process)
        if self._cancelled.is_set() or bool(is_cancelled and is_cancelled()):
            raise MediaError(MediaErrorCode.CANCELLED, "Operação cancelada.")
        if exceeded:
            raise MediaError(
                MediaErrorCode.DOWNLOAD_FAILED,
                "A resposta do yt-dlp excedeu o limite de segurança.",
            )
        if process.returncode != 0:
            detail = sanitize_technical_text(
                stderr[:MAX_STDERR_BYTES].decode("utf-8", errors="replace")
            )
            code, message = _classify_failure(detail)
            raise MediaError(code, message, technical_detail=detail or None)
        return stdout

    def _capture(
        self,
        process: subprocess.Popen[bytes],
        *,
        max_stdout: int,
        is_cancelled: Callable[[], bool] | None,
        on_progress: Callable[[DownloadProgress], None] | None,
        progress_format_ids: tuple[str, ...],
    ) -> tuple[bytes, bytes, bool]:
        if process.stdout is None or process.stderr is None:
            _terminate_process(process)
            raise MediaError(MediaErrorCode.DOWNLOAD_FAILED, "Falha ao capturar o yt-dlp.")
        stdout = bytearray()
        stderr = bytearray()
        exceeded = threading.Event()
        progress_reporter = (
            _DownloadProgressAggregator(progress_format_ids, on_progress).report
            if on_progress is not None and progress_format_ids
            else None
        )
        stdout_reader = threading.Thread(
            target=_drain_stdout,
            args=(process.stdout, stdout, max_stdout, exceeded, process, progress_reporter),
            name="noxflow-ytdlp-media-stdout",
        )
        stderr_reader = threading.Thread(
            target=_drain_bytes,
            args=(process.stderr, stderr, MAX_STDERR_BYTES, progress_reporter),
            name="noxflow-ytdlp-media-stderr",
        )
        stdout_reader.start()
        stderr_reader.start()
        deadline = time.monotonic() + self.timeout_seconds
        try:
            while process.poll() is None:
                if self._cancelled.is_set() or bool(is_cancelled and is_cancelled()):
                    _terminate_process(process)
                    raise MediaError(MediaErrorCode.CANCELLED, "Operação cancelada.")
                if exceeded.is_set():
                    _terminate_process(process)
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    _terminate_process(process)
                    raise MediaError(
                        MediaErrorCode.TIMEOUT,
                        "A operação de mídia excedeu o tempo limite.",
                    )
                with suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=min(_PROCESS_POLL_SECONDS, remaining))
        finally:
            stdout_reader.join(timeout=0.5)
            stderr_reader.join(timeout=0.5)
            if stdout_reader.is_alive() or stderr_reader.is_alive():
                _terminate_process(process)
                stdout_reader.join(timeout=2.0)
                stderr_reader.join(timeout=2.0)
        return bytes(stdout), bytes(stderr), exceeded.is_set()


def _base_args(socket_timeout_seconds: int, *, skip_download: bool = True) -> list[str]:
    args = [
        *ytdlp_command(),
        "--ignore-config",
        "--no-plugin-dirs",
        "--no-cache-dir",
        "--no-js-runtimes",
        "--no-remote-components",
        "--no-playlist",
        "--quiet",
        "--no-warnings",
        "--socket-timeout",
        str(socket_timeout_seconds),
        "--retries",
        "2",
        "--fragment-retries",
        "2",
        "--match-filter",
        "live_status != is_live",
    ]
    if skip_download:
        args.append("--skip-download")
    return args


_THUMBNAIL_URLS = (
    "https://i.ytimg.com/vi/{video_id}/maxresdefault.jpg",
    "https://i.ytimg.com/vi/{video_id}/hqdefault.jpg",
)
_THUMBNAIL_TIMEOUT_SECONDS = 15.0
_MAX_THUMBNAIL_BYTES = 5 * 1024 * 1024
_JPEG_MAGIC = b"\xff\xd8\xff"


def _fetch_thumbnail(url: str) -> bytes | None:
    """Return the image bytes, or ``None`` when the CDN has no such thumbnail (404/too large)."""

    request = urllib.request.Request(url, headers={"User-Agent": "NoxFlow"})
    try:
        with urllib.request.urlopen(request, timeout=_THUMBNAIL_TIMEOUT_SECONDS) as response:
            data: bytes = response.read(_MAX_THUMBNAIL_BYTES + 1)
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            return None
        raise
    if len(data) > _MAX_THUMBNAIL_BYTES:
        return None
    return data


def _decode_metadata(stdout: bytes) -> object:
    try:
        return json.loads(stdout.decode("utf-8"), parse_constant=_reject_json_constant)
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise MediaError(
            MediaErrorCode.DOWNLOAD_FAILED,
            "O yt-dlp retornou uma lista de formatos inválida.",
        ) from exc


def _normalize_format(raw: object) -> MediaFormat | None:
    if not isinstance(raw, Mapping):
        return None
    format_id = _text(raw.get("format_id"), 128)
    ext = _text(raw.get("ext"), 16)
    if format_id is None or not _FORMAT_ID.fullmatch(format_id) or ext is None:
        return None
    video_codec = _codec(raw.get("vcodec"))
    audio_codec = _codec(raw.get("acodec"))
    if video_codec is None and audio_codec is None:
        return None
    try:
        return MediaFormat(
            format_id=format_id,
            ext=ext.casefold(),
            width=_positive_int(raw.get("width")),
            height=_positive_int(raw.get("height")),
            fps=_positive_float(raw.get("fps")),
            video_codec=video_codec,
            audio_codec=audio_codec,
            dynamic_range=_text(raw.get("dynamic_range"), 40),
            filesize=_positive_int(raw.get("filesize")),
            filesize_approx=_positive_int(raw.get("filesize_approx")),
            video_bitrate_kbps=_positive_float(raw.get("vbr")),
            audio_bitrate_kbps=_positive_float(raw.get("abr")),
        )
    except (OverflowError, TypeError, ValueError, ValidationError):
        return None


def _plan_format_ids(plan: VideoOutputPlan) -> tuple[str, ...]:
    identifiers = (plan.video_format_id,) + (
        (plan.audio_format_id,) if plan.audio_format_id is not None else ()
    )
    if len(set(identifiers)) != len(identifiers) or not all(
        _FORMAT_ID.fullmatch(item) for item in identifiers
    ):
        raise MediaError(MediaErrorCode.FORMAT_UNAVAILABLE, "O plano contém formatos inválidos.")
    return identifiers


def _prepare_staging(path: Path) -> Path:
    try:
        if path.exists() and (path.is_symlink() or not path.is_dir()):
            raise MediaError(
                MediaErrorCode.DESTINATION_UNAVAILABLE,
                "O diretório temporário de mídia é inválido.",
            )
        path.mkdir(parents=True, exist_ok=True)
        return path.resolve(strict=True)
    except PermissionError as exc:
        raise MediaError(
            MediaErrorCode.PERMISSION_DENIED,
            "Sem permissão para usar o diretório temporário de mídia.",
        ) from exc
    except OSError as exc:
        if exc.errno == errno.ENOSPC:
            raise MediaError(
                MediaErrorCode.DISK_FULL,
                "Não há espaço para preparar o download.",
            ) from exc
        raise MediaError(
            MediaErrorCode.DESTINATION_UNAVAILABLE,
            "Não foi possível preparar o diretório temporário de mídia.",
            technical_detail=sanitize_technical_text(str(exc)),
        ) from exc


def _find_exact_download(root: Path, video_id: str, format_id: str) -> Path:
    prefix = f"{video_id}.{format_id}."
    candidates = [
        item
        for item in root.iterdir()
        if item.is_file()
        and not item.is_symlink()
        and item.name.startswith(prefix)
        and not item.name.endswith((".part", ".ytdl", ".temp"))
    ]
    if len(candidates) != 1:
        raise MediaError(
            MediaErrorCode.DOWNLOAD_FAILED,
            f"O yt-dlp não produziu exatamente a stream planejada {format_id}.",
        )
    candidate = candidates[0].resolve(strict=True)
    if candidate.parent != root or candidate.stat().st_size <= 0:
        raise MediaError(MediaErrorCode.DOWNLOAD_FAILED, "A stream obtida é inválida.")
    return candidate


@dataclass(frozen=True, slots=True)
class _ProgressSample:
    format_id: str
    progress: DownloadProgress


class _DownloadProgressAggregator:
    """Combine sequential yt-dlp stream phases into one monotonic byte count."""

    def __init__(
        self,
        format_ids: tuple[str, ...],
        callback: Callable[[DownloadProgress], None],
    ) -> None:
        self._format_ids = format_ids
        self._callback = callback
        self._downloaded = {format_id: 0 for format_id in format_ids}
        self._totals: dict[str, int] = {}
        self._last_reported = -1
        self._lock = threading.Lock()

    def report(self, sample: _ProgressSample) -> None:
        if sample.format_id not in self._downloaded:
            return
        with self._lock:
            previous = self._downloaded[sample.format_id]
            if sample.progress.downloaded_bytes <= previous:
                return
            self._downloaded[sample.format_id] = sample.progress.downloaded_bytes
            if sample.format_id not in self._totals and sample.progress.total_bytes is not None:
                self._totals[sample.format_id] = max(
                    sample.progress.downloaded_bytes, sample.progress.total_bytes
                )
            completed = sum(self._downloaded.values())
            if completed <= self._last_reported:
                return
            self._last_reported = completed
            total = (
                sum(self._totals[format_id] for format_id in self._format_ids)
                if len(self._totals) == len(self._format_ids)
                else None
            )
            if total is not None:
                total = max(total, completed)
            speed = sample.progress.speed_bytes_per_second
            eta = (
                (total - completed) / speed
                if total is not None and speed is not None and speed > 0
                else None
            )
            progress = DownloadProgress(
                downloaded_bytes=completed,
                total_bytes=total,
                speed_bytes_per_second=speed,
                eta_seconds=eta,
            )
            with suppress(Exception):
                self._callback(progress)


def _drain_stdout(
    stream: BinaryIO,
    target: bytearray,
    limit: int,
    exceeded: threading.Event,
    process: subprocess.Popen[bytes],
    on_progress: Callable[[_ProgressSample], None] | None,
) -> None:
    try:
        while line := stream.readline(64 * 1024):
            remaining = limit + 1 - len(target)
            if remaining > 0:
                target.extend(line[:remaining])
            if len(target) > limit:
                exceeded.set()
                _terminate_process(process)
                return
            if on_progress is not None:
                progress = _parse_progress(line)
                if progress is not None:
                    with suppress(Exception):
                        on_progress(progress)
    finally:
        stream.close()


def _drain_bytes(
    stream: BinaryIO,
    target: bytearray,
    limit: int,
    on_progress: Callable[[_ProgressSample], None] | None,
) -> None:
    try:
        while chunk := stream.readline(64 * 1024):
            remaining = limit - len(target)
            if remaining > 0:
                target.extend(chunk[:remaining])
            if on_progress is not None:
                progress = _parse_progress(chunk)
                if progress is not None:
                    with suppress(Exception):
                        on_progress(progress)
    finally:
        stream.close()


def _parse_progress(line: bytes) -> _ProgressSample | None:
    try:
        value = line.decode("utf-8", errors="strict").strip()
    except UnicodeDecodeError:
        return None
    if not value.startswith(_PROGRESS_PREFIX):
        return None
    fields = value.removeprefix(_PROGRESS_PREFIX).split("|")
    if len(fields) != 6 or not _FORMAT_ID.fullmatch(fields[0]):
        return None
    downloaded = _progress_int(fields[1])
    if downloaded is None:
        return None
    exact_total = _progress_int(fields[2])
    estimated_total = _progress_int(fields[3])
    return _ProgressSample(
        format_id=fields[0],
        progress=DownloadProgress(
            downloaded_bytes=downloaded,
            total_bytes=exact_total or estimated_total,
            speed_bytes_per_second=_progress_float(fields[4]),
            eta_seconds=_progress_float(fields[5]),
        ),
    )


def _progress_int(value: str) -> int | None:
    number = _progress_float(value)
    return int(number) if number is not None and number >= 0 else None


def _progress_float(value: str) -> float | None:
    if value.casefold() in {"none", "na", "n/a", "unknown"}:
        return None
    try:
        number = float(value)
    except ValueError:
        return None
    return number if number >= 0 and number < float("inf") else None


def _classify_failure(detail: str) -> tuple[MediaErrorCode, str]:
    lowered = detail.casefold()
    if "requested format is not available" in lowered:
        return MediaErrorCode.FORMAT_UNAVAILABLE, "O formato planejado não está mais disponível."
    if "live event will begin" in lowered or "is live" in lowered:
        return MediaErrorCode.FORMAT_UNAVAILABLE, "Lives em andamento não são suportadas."
    if any(
        term in lowered for term in ("dns", "network", "connection", "timed out", "name resolution")
    ):
        return MediaErrorCode.NETWORK_ERROR, "Não foi possível acessar o YouTube."
    if "no space left on device" in lowered:
        return MediaErrorCode.DISK_FULL, "O espaço em disco terminou durante o download."
    return MediaErrorCode.DOWNLOAD_FAILED, "O yt-dlp não conseguiu obter a mídia planejada."


def _terminate_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    _signal_process_tree(process, signal.SIGTERM)
    with suppress(subprocess.TimeoutExpired):
        process.wait(timeout=_KILL_GRACE_SECONDS)
    if process.poll() is None:
        _signal_process_tree(process, _FORCE_KILL_SIGNAL)
        with suppress(subprocess.TimeoutExpired):
            process.wait(timeout=2.0)


def _kill_and_reap(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        _signal_process_tree(process, _FORCE_KILL_SIGNAL)
    with suppress(subprocess.TimeoutExpired):
        process.wait(timeout=2.0)


def _signal_process_tree(process: subprocess.Popen[bytes], sig: int) -> None:
    signal_owned_process_tree(process, sig)


def _kill_process_group(pid: int, sig: int) -> None:
    killpg = getattr(os, "killpg", None)
    if callable(killpg):
        killpg(pid, sig)


def _validate_video_id(video_id: str) -> None:
    if not _VIDEO_ID.fullmatch(video_id):
        raise MediaError(MediaErrorCode.DOWNLOAD_FAILED, "ID de vídeo inválido.")


def _video_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def _text(value: object, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = " ".join(value.split())
    return normalized[:limit] if normalized else None


def _codec(value: object) -> str | None:
    text = _text(value, 80)
    return None if text is None or text.casefold() == "none" else text


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    if isinstance(value, float) and not value.is_integer():
        return None
    return int(value)


def _positive_float(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        return None
    number = float(value)
    return number if number < float("inf") else None


def _natural_key(value: str) -> tuple[tuple[int, int | str], ...]:
    return tuple(
        (0, int(part)) if part.isdigit() else (1, part.casefold())
        for part in re.split(r"(\d+)", value)
        if part
    )


def _format_sort_key(item: MediaFormat) -> tuple[object, ...]:
    return (
        _natural_key(item.format_id),
        item.ext,
        item.width or 0,
        item.height or 0,
        item.fps or 0.0,
        item.video_codec or "",
        item.audio_codec or "",
        item.dynamic_range or "",
        item.filesize or 0,
        item.filesize_approx or 0,
        item.video_bitrate_kbps or 0.0,
        item.audio_bitrate_kbps or 0.0,
    )


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"constante JSON inválida: {value}")

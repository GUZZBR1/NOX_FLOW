"""Hardened yt-dlp adapter for existing subtitle tracks only."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from typing import BinaryIO

from noxflow.domain.errors import ValidationError
from noxflow.domain.sanitization import sanitize_technical_text
from noxflow.domain.transcript import (
    SubtitleTrack,
    TrackType,
    TranscriptError,
    TranscriptErrorCode,
)
from noxflow.ports.transcript import TranscriptSource

MAX_METADATA_BYTES = 8 * 1024 * 1024
MAX_SOURCE_BYTES = 16 * 1024 * 1024
MAX_STDERR_BYTES = 4096
_KILL_GRACE_SECONDS = 0.05
_PROCESS_POLL_SECONDS = 0.05
_SUPPORTED_SOURCE_FORMATS = frozenset({"srt", "vtt"})
_FORCE_KILL_SIGNAL = int(getattr(signal, "SIGKILL", 9))


class YtDlpTranscriptSource:
    """Discover and obtain only subtitle files already exposed by YouTube."""

    def __init__(self, *, timeout_seconds: float = 60.0) -> None:
        self.timeout_seconds = timeout_seconds
        self._process: subprocess.Popen[bytes] | None = None
        self._cancelled = threading.Event()
        self._lock = threading.Lock()

    def prepare(self) -> None:
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                raise TranscriptError(
                    TranscriptErrorCode.INTERNAL,
                    "Já existe uma operação de transcrição em andamento.",
                )
            self._process = None
            self._cancelled.clear()

    def cancel(self) -> None:
        self._cancelled.set()
        with self._lock:
            process = self._process
        if process is None:
            return
        _signal_process_tree(process, signal.SIGTERM)
        timer = threading.Timer(_KILL_GRACE_SECONDS, self._kill_if_current, args=(process,))
        timer.name = "noxflow-ytdlp-transcript-cancel"
        timer.daemon = True
        timer.start()

    def discover(self, video_id: str) -> tuple[SubtitleTrack, ...]:
        _validate_video_id(video_id)
        args = [*_base_args(), "--dump-single-json", _video_url(video_id)]
        stdout = self._run(args, max_stdout=MAX_METADATA_BYTES)
        try:
            payload = json.loads(stdout.decode("utf-8"), parse_constant=_reject)
        except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
            raise TranscriptError(
                TranscriptErrorCode.SOURCE_INVALID,
                "Não foi possível interpretar as faixas de transcrição.",
            ) from exc
        if not isinstance(payload, dict) or payload.get("id") != video_id:
            raise TranscriptError(
                TranscriptErrorCode.SOURCE_INVALID,
                "A descoberta retornou dados inválidos.",
            )
        tracks = [
            *_tracks(payload.get("subtitles"), video_id, TrackType.MANUAL),
            *_tracks(
                payload.get("automatic_captions"),
                video_id,
                TrackType.AUTOMATIC,
            ),
        ]
        unique: dict[tuple[str, str, TrackType], SubtitleTrack] = {}
        for track in sorted(
            tracks,
            key=lambda item: (
                item.stable_key[0],
                item.stable_key[1],
                0 if item.track_type is TrackType.MANUAL else 1,
                item.language_code.casefold(),
                item.source_format,
                item.language_name.casefold(),
            ),
        ):
            unique.setdefault(track.stable_key, track)
        return tuple(unique.values())

    def obtain(
        self,
        track: SubtitleTrack,
        *,
        is_cancelled: Callable[[], bool],
    ) -> TranscriptSource:
        if is_cancelled() or self._cancelled.is_set():
            raise TranscriptError(TranscriptErrorCode.CANCELLED, "Operação cancelada.")
        source_format = track.source_format.casefold()
        if source_format not in _SUPPORTED_SOURCE_FORMATS:
            raise TranscriptError(
                TranscriptErrorCode.SOURCE_INVALID,
                "O formato-fonte da transcrição não é suportado.",
            )
        with tempfile.TemporaryDirectory(prefix="noxflow-transcript-") as temporary:
            root = Path(temporary)
            args = [
                *_base_args(),
                "--write-subs" if track.track_type is TrackType.MANUAL else "--write-auto-subs",
                "--sub-langs",
                track.language_code,
                "--sub-format",
                source_format,
                "--paths",
                f"home:{root}",
                "--output",
                "%(id)s.%(ext)s",
                _video_url(track.video_id),
            ]
            self._run(
                args,
                max_stdout=64 * 1024,
                is_cancelled=is_cancelled,
            )
            if is_cancelled() or self._cancelled.is_set():
                raise TranscriptError(TranscriptErrorCode.CANCELLED, "Operação cancelada.")
            expected_name = f"{track.video_id}.{track.language_code}.{source_format}"
            candidates = [
                path for path in root.iterdir() if path.is_file() and path.name == expected_name
            ]
            if len(candidates) != 1:
                raise TranscriptError(
                    TranscriptErrorCode.TRACK_UNAVAILABLE,
                    "A faixa escolhida não está mais disponível.",
                )
            source = candidates[0]
            try:
                size = source.stat().st_size
                if size <= 0:
                    raise TranscriptError(
                        TranscriptErrorCode.TRANSCRIPT_EMPTY,
                        "A transcrição obtida está vazia.",
                    )
                if size > MAX_SOURCE_BYTES:
                    raise TranscriptError(
                        TranscriptErrorCode.SOURCE_TOO_LARGE,
                        "A transcrição excedeu o limite de segurança.",
                    )
                content = source.read_text(encoding="utf-8-sig")
            except UnicodeError as exc:
                raise TranscriptError(
                    TranscriptErrorCode.SOURCE_INVALID,
                    "A transcrição não está em UTF-8 válido.",
                ) from exc
            except OSError as exc:
                raise TranscriptError(
                    TranscriptErrorCode.SOURCE_DOWNLOAD_FAILED,
                    "Não foi possível ler a transcrição obtida.",
                    technical_detail=sanitize_technical_text(str(exc)),
                ) from exc
            return TranscriptSource(source.suffix.lstrip(".").lower(), content)

    def _run(
        self,
        args: list[str],
        *,
        max_stdout: int,
        is_cancelled: Callable[[], bool] | None = None,
    ) -> bytes:
        try:
            process = subprocess.Popen(
                args,
                shell=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=False,
                start_new_session=True,
            )
        except FileNotFoundError as exc:
            raise TranscriptError(
                TranscriptErrorCode.TOOL_MISSING,
                "O yt-dlp não está disponível nesta instalação.",
            ) from exc
        except OSError as exc:
            raise TranscriptError(
                TranscriptErrorCode.SOURCE_DOWNLOAD_FAILED,
                "Não foi possível iniciar a obtenção da transcrição.",
                technical_detail=sanitize_technical_text(str(exc)),
            ) from exc
        with self._lock:
            self._process = process
        try:
            stdout, stderr, output_exceeded = self._capture(
                process,
                max_stdout=max_stdout,
                is_cancelled=is_cancelled,
            )
        finally:
            with self._lock:
                if self._process is process:
                    self._process = None
        if self._cancelled.is_set() or bool(is_cancelled and is_cancelled()):
            raise TranscriptError(TranscriptErrorCode.CANCELLED, "Operação cancelada.")
        if output_exceeded:
            raise TranscriptError(
                TranscriptErrorCode.SOURCE_TOO_LARGE,
                "A resposta externa excedeu o limite de segurança.",
            )
        if process.returncode != 0:
            detail = sanitize_technical_text(
                stderr[:MAX_STDERR_BYTES].decode("utf-8", errors="replace")
            )
            code, message = _classify_failure(detail)
            raise TranscriptError(
                code,
                message,
                technical_detail=detail or None,
            )
        return stdout

    def _capture(
        self,
        process: subprocess.Popen[bytes],
        *,
        max_stdout: int,
        is_cancelled: Callable[[], bool] | None,
    ) -> tuple[bytes, bytes, bool]:
        if process.stdout is None or process.stderr is None:
            _terminate_process(process)
            raise TranscriptError(
                TranscriptErrorCode.INTERNAL,
                "Não foi possível capturar a resposta do yt-dlp.",
            )
        stdout = bytearray()
        stderr = bytearray()
        output_exceeded = threading.Event()
        readers = (
            threading.Thread(
                target=_drain,
                args=(process.stdout, stdout, max_stdout, output_exceeded, process),
                name="noxflow-ytdlp-transcript-stdout",
            ),
            threading.Thread(
                target=_drain,
                args=(process.stderr, stderr, MAX_STDERR_BYTES, None, process),
                name="noxflow-ytdlp-transcript-stderr",
            ),
        )
        for reader in readers:
            reader.start()
        deadline = time.monotonic() + self.timeout_seconds
        try:
            while process.poll() is None:
                if self._cancelled.is_set() or bool(is_cancelled and is_cancelled()):
                    _terminate_process(process)
                    raise TranscriptError(
                        TranscriptErrorCode.CANCELLED,
                        "Operação cancelada.",
                    )
                if output_exceeded.is_set():
                    _terminate_process(process)
                    break
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    _terminate_process(process)
                    raise TranscriptError(
                        TranscriptErrorCode.TIMEOUT,
                        "A operação de transcrição excedeu o tempo limite.",
                    )
                with suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=min(_PROCESS_POLL_SECONDS, remaining))
        finally:
            for reader in readers:
                reader.join(timeout=0.5)
            if any(reader.is_alive() for reader in readers):
                _terminate_process(process)
                for reader in readers:
                    reader.join(timeout=2.0)
        return bytes(stdout), bytes(stderr), output_exceeded.is_set()

    def _kill_if_current(self, process: subprocess.Popen[bytes]) -> None:
        with self._lock:
            current = self._process is process
        if current and process.poll() is None:
            _signal_process_tree(process, _FORCE_KILL_SIGNAL)


def _base_args() -> list[str]:
    return [
        sys.executable,
        "-m",
        "yt_dlp",
        "--ignore-config",
        "--no-plugin-dirs",
        "--no-cache-dir",
        "--no-js-runtimes",
        "--no-remote-components",
        "--skip-download",
        "--no-playlist",
        "--quiet",
        "--no-warnings",
    ]


def _tracks(
    value: object,
    video_id: str,
    track_type: TrackType,
) -> list[SubtitleTrack]:
    if not isinstance(value, dict):
        return []
    result: list[SubtitleTrack] = []
    for language, formats in value.items():
        if (
            not isinstance(language, str)
            or language.casefold() == "live_chat"
            or not isinstance(formats, list)
        ):
            continue
        supported = [
            entry
            for entry in formats
            if isinstance(entry, dict)
            and isinstance(entry.get("ext"), str)
            and entry["ext"].lower() in _SUPPORTED_SOURCE_FORMATS
        ]
        if not supported:
            continue
        preferred = min(
            supported,
            key=lambda entry: (
                0 if entry["ext"].lower() == "vtt" else 1,
                _bounded(entry.get("name"), 120) or "",
                _bounded(entry.get("url"), 2_048) or "",
            ),
        )
        name = _bounded(preferred.get("name"), 120) or language
        try:
            result.append(
                SubtitleTrack(
                    video_id=video_id,
                    language_code=language,
                    language_name=name,
                    track_type=track_type,
                    source_format=str(preferred["ext"]).lower(),
                    source_reference=_video_url(video_id),
                )
            )
        except ValidationError:
            continue
    return result


def _validate_video_id(video_id: str) -> None:
    if len(video_id) != 11 or not all(char.isalnum() or char in "_-" for char in video_id):
        raise TranscriptError(TranscriptErrorCode.SOURCE_INVALID, "ID de vídeo inválido.")


def _video_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def _bounded(value: object, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = " ".join(value.split())
    return normalized[:limit] if normalized else None


def _signal_process_tree(process: subprocess.Popen[bytes], sig: int) -> None:
    if process.poll() is not None:
        return
    if os.name == "posix":
        with suppress(ProcessLookupError):
            _kill_process_group(process.pid, sig)
        return
    process.kill()


def _kill_process_group(pid: int, sig: int) -> None:
    killpg = getattr(os, "killpg", None)
    if callable(killpg):
        killpg(pid, sig)


def _classify_failure(detail: str) -> tuple[TranscriptErrorCode, str]:
    lowered = detail.casefold()
    if "no module named yt_dlp" in lowered:
        return (
            TranscriptErrorCode.TOOL_MISSING,
            "O yt-dlp não está disponível nesta instalação.",
        )
    if "unsupported python version" in lowered or ("version" in lowered and "required" in lowered):
        return (
            TranscriptErrorCode.TOOL_INCOMPATIBLE,
            "A versão do yt-dlp é incompatível.",
        )
    if (
        "no subtitles" in lowered
        or "did not get any subtitles" in lowered
        or "requested format is not available" in lowered
        or "subtitle is not available" in lowered
    ):
        return (
            TranscriptErrorCode.TRACK_UNAVAILABLE,
            "A faixa escolhida não está mais disponível.",
        )
    if any(
        term in lowered
        for term in (
            "dns",
            "network",
            "connection",
            "timed out",
            "name resolution",
            "temporary failure in name",
            "no route to host",
        )
    ):
        return (
            TranscriptErrorCode.NETWORK_ERROR,
            "Não foi possível acessar o YouTube. Verifique a conexão.",
        )
    return (
        TranscriptErrorCode.SOURCE_DOWNLOAD_FAILED,
        "Não foi possível obter as faixas de transcrição.",
    )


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


def _drain(
    stream: BinaryIO,
    target: bytearray,
    limit: int,
    exceeded: threading.Event | None,
    process: subprocess.Popen[bytes],
) -> None:
    try:
        while chunk := stream.read(64 * 1024):
            remaining = limit + 1 - len(target)
            if remaining > 0:
                target.extend(chunk[:remaining])
            if exceeded is not None and len(target) > limit:
                exceeded.set()
                _signal_process_tree(process, _FORCE_KILL_SIGNAL)
                return
    finally:
        stream.close()


def _reject(value: str) -> None:
    raise ValueError(f"constante JSON inválida: {value}")

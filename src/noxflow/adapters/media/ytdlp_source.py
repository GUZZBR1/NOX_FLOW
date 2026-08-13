"""yt-dlp adapter for multi-item sources (playlists and channels).

The adapter invokes ``python -m yt_dlp`` with hardening flags inherited
from M2 plus ``--flat-playlist`` and ``--dump-json``. Each JSON line in
stdout becomes a :class:`SourceItem`; nothing else is persisted.

Hardening (reused and tightened):

* ``shell=False``;
* stdout / stderr limits (16 MiB / 4 KiB);
* start_new_session on POSIX; ``os.killpg`` on cancel and timeout;
* cooperative ``is_cancelled`` check between every parsed item;
* no cookies, no login, no remote components, no JS runtimes, no cache;
* ``--skip-download`` plus ``--flat-playlist`` (no per-item page fetch).
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import sys
import threading
from collections.abc import Callable
from contextlib import suppress
from datetime import date
from typing import IO, Any

from noxflow.domain.sanitization import sanitize_technical_text
from noxflow.domain.source import (
    LocalItemState,
    SourceAnalysisError,
    SourceAnalysisErrorCode,
    SourceItem,
    SourceKind,
    SourceRef,
)
from noxflow.domain.video import Availability

_MAX_STDOUT = 16 * 1024 * 1024
_MAX_STDERR = 4096
_FORCE_KILL_SIGNAL = int(getattr(signal, "SIGKILL", 9))
_MAX_LINE = 64 * 1024
_CANCEL_KILL_GRACE_SECONDS = 0.05

_ID = re.compile(r"^[A-Za-z0-9_-]{11}$", re.ASCII)
_DATE = re.compile(r"^\d{8}$", re.ASCII)


class YtDlpSourceAnalyzer:
    """Adapter for ``yt-dlp --flat-playlist --dump-json``."""

    def __init__(self, *, timeout_seconds: float = 180.0) -> None:
        self.timeout_seconds = timeout_seconds
        self._process: subprocess.Popen[bytes] | None = None
        self._cancelled = threading.Event()
        self._lock = threading.Lock()

    def prepare(self) -> None:
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                raise SourceAnalysisError(
                    SourceAnalysisErrorCode.INTERNAL,
                    "Já existe uma análise em andamento.",
                )
            self._process = None
            self._cancelled.clear()

    def cancel(self) -> None:
        self._cancelled.set()
        with self._lock:
            process = self._process
        if process is not None:
            _signal_process_tree(process, signal.SIGTERM)
            escalation = threading.Timer(
                _CANCEL_KILL_GRACE_SECONDS,
                self._force_kill_if_active,
                args=(process,),
            )
            escalation.name = "noxflow-ytdlp-source-cancel-escalation"
            escalation.daemon = True
            escalation.start()

    def _force_kill_if_active(self, process: subprocess.Popen[bytes]) -> None:
        with self._lock:
            is_current = self._process is process
        if is_current and process.poll() is None:
            _signal_process_tree(process, _FORCE_KILL_SIGNAL)

    def analyze(
        self,
        source: SourceRef,
        *,
        on_item: Callable[[SourceItem], None],
        is_cancelled: Callable[[], bool],
    ) -> None:
        args = [
            sys.executable,
            "-m",
            "yt_dlp",
            "--ignore-config",
            "--no-plugin-dirs",
            "--no-cache-dir",
            "--no-js-runtimes",
            "--no-remote-components",
            "--skip-download",
            "--flat-playlist",
            "--dump-json",
            "--quiet",
            "--no-warnings",
            "--no-playlist-reverse",  # deterministic order
            source.canonical_url,
        ]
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
            raise SourceAnalysisError(
                SourceAnalysisErrorCode.TOOL_MISSING,
                "O yt-dlp não está disponível nesta instalação.",
            ) from exc
        except OSError as exc:
            raise SourceAnalysisError(
                SourceAnalysisErrorCode.PROCESS_FAILED,
                "Não foi possível iniciar o yt-dlp.",
                technical_detail=sanitize_technical_text(str(exc)),
            ) from exc

        with self._lock:
            self._process = process
        if self._cancelled.is_set() or is_cancelled():
            _signal_process_tree(process, signal.SIGTERM)

        try:
            self._drive(
                process,
                source=source,
                on_item=on_item,
                is_cancelled=is_cancelled,
            )
        except SourceAnalysisError:
            raise
        except Exception as exc:
            raise SourceAnalysisError(
                SourceAnalysisErrorCode.INTERNAL,
                "Falha interna ao processar a resposta do yt-dlp.",
                technical_detail=sanitize_technical_text(str(exc)),
            ) from exc
        finally:
            with self._lock:
                self._process = None

    # ------------------------------------------------------------------
    # Internal streaming
    # ------------------------------------------------------------------

    def _drive(
        self,
        process: subprocess.Popen[bytes],
        *,
        source: SourceRef,
        on_item: Callable[[SourceItem], None],
        is_cancelled: Callable[[], bool],
    ) -> None:
        if process.stdout is None or process.stderr is None:
            raise SourceAnalysisError(
                SourceAnalysisErrorCode.INTERNAL,
                "Não foi possível capturar a resposta do yt-dlp.",
            )
        stdout = process.stdout
        stderr = process.stderr

        # Read stderr in a background thread to keep the pipe from blocking
        # the child process when stderr is large. The actual content is
        # read after the process exits (see below) so we don't race on
        # it while the child is still writing.
        stderr_chunks: list[bytes] = []
        stderr_lock = threading.Lock()

        def drain_stderr() -> None:
            try:
                while chunk := stderr.read(1024):
                    with stderr_lock:
                        stderr_chunks.append(chunk[:_MAX_STDERR])
            except Exception:
                return

        stderr_thread = threading.Thread(
            target=drain_stderr,
            name="noxflow-ytdlp-source-stderr",
            daemon=True,
        )
        stderr_thread.start()

        output_exceeded = threading.Event()
        timed_out = threading.Event()

        def expire() -> None:
            timed_out.set()
            _signal_process_tree(process, _FORCE_KILL_SIGNAL)

        watchdog = threading.Timer(self.timeout_seconds, expire)
        watchdog.name = "noxflow-ytdlp-source-timeout"
        watchdog.daemon = True
        watchdog.start()
        items_seen = 0
        stdout_bytes = 0
        try:
            with stdout:
                position = 0
                while True:
                    if self._cancelled.is_set() or is_cancelled():
                        _signal_process_tree(process, signal.SIGTERM)
                        raise SourceAnalysisError(
                            SourceAnalysisErrorCode.CANCELLED,
                            "A análise foi cancelada.",
                        )
                    line = stdout.readline(_MAX_LINE + 1)
                    if not line:
                        break
                    stdout_bytes += len(line)
                    if stdout_bytes > _MAX_STDOUT:
                        output_exceeded.set()
                        _signal_process_tree(process, _FORCE_KILL_SIGNAL)
                        raise SourceAnalysisError(
                            SourceAnalysisErrorCode.OUTPUT_LIMIT,
                            "A resposta externa excedeu o limite de segurança.",
                        )
                    if len(line) > _MAX_LINE:
                        output_exceeded.set()
                        _signal_process_tree(process, _FORCE_KILL_SIGNAL)
                        raise SourceAnalysisError(
                            SourceAnalysisErrorCode.OUTPUT_LIMIT,
                            "A resposta externa excedeu o limite de segurança.",
                        )
                    if output_exceeded.is_set():
                        continue
                    text = line.decode("utf-8", errors="replace").strip()
                    if not text:
                        continue
                    try:
                        payload = json.loads(text, parse_constant=_reject_json_constant)
                    except (json.JSONDecodeError, ValueError) as exc:
                        raise SourceAnalysisError(
                            SourceAnalysisErrorCode.INVALID_RESPONSE,
                            "O yt-dlp retornou uma resposta inválida.",
                            technical_detail=sanitize_technical_text(str(exc)),
                        ) from exc
                    if not isinstance(payload, dict):
                        continue
                    position += 1
                    try:
                        item = _item_from_ytdlp(payload, position)
                    except _SkipItem:
                        continue
                    except _ExternalResponseError as exc:
                        raise SourceAnalysisError(
                            SourceAnalysisErrorCode.INVALID_RESPONSE,
                            "O yt-dlp retornou uma resposta inválida.",
                            technical_detail=exc.detail,
                        ) from exc
                    on_item(item)
                    items_seen += 1
        finally:
            watchdog.cancel()
            stderr_thread.join(timeout=0.5)

        if self._cancelled.is_set() or is_cancelled():
            raise SourceAnalysisError(
                SourceAnalysisErrorCode.CANCELLED,
                "A análise foi cancelada.",
            )
        if timed_out.is_set():
            raise SourceAnalysisError(
                SourceAnalysisErrorCode.TIMEOUT,
                "A análise excedeu o tempo limite. Tente novamente.",
            )

        try:
            returncode = process.wait(timeout=2.0)
        except subprocess.TimeoutExpired as exc:
            _signal_process_tree(process, _FORCE_KILL_SIGNAL)
            raise SourceAnalysisError(
                SourceAnalysisErrorCode.TIMEOUT,
                "A análise excedeu o tempo limite. Tente novamente.",
            ) from exc

        if output_exceeded.is_set():
            raise SourceAnalysisError(
                SourceAnalysisErrorCode.OUTPUT_LIMIT,
                "A resposta externa excedeu o limite de segurança.",
            )

        if returncode != 0:
            with stderr_lock:
                stderr_bytes = b"".join(stderr_chunks)[:_MAX_STDERR]
            detail = sanitize_technical_text(stderr_bytes.decode("utf-8", errors="replace"))
            code, message = _classify_failure(detail)
            raise SourceAnalysisError(code, message, technical_detail=detail or None)

        if items_seen == 0:
            # Channel might be empty or private without items; treat as
            # recoverable error so the UI can show a useful message.
            raise SourceAnalysisError(
                SourceAnalysisErrorCode.NO_RESULTS,
                (
                    "A origem não retornou itens."
                    if source.kind is SourceKind.CHANNEL
                    else "A playlist não retornou itens."
                ),
            )


# ----------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------


class _SkipItem(Exception):
    """Raised when an item should be ignored without failing the run."""


class _ExternalResponseError(Exception):
    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


def _drain_stderr(stream: IO[bytes], chunks: list[bytes], lock: threading.Lock) -> None:
    """DEPRECATED: stderr is drained inline by ``_drive``.

    Kept for backward compatibility with earlier callers/tests.
    """
    del stream, chunks, lock


def _item_from_ytdlp(data: dict[str, Any], position: int) -> SourceItem:
    raw_id = data.get("id")
    if not isinstance(raw_id, str) or not _ID.fullmatch(raw_id):
        raise _SkipItem()
    availability_raw = str(data.get("availability", "")).lower()
    title_value = data.get("title")
    if not isinstance(title_value, str) or not title_value.strip():
        if availability_raw in {"private", "unavailable", "needs_auth"}:
            title = "Vídeo indisponível"
        else:
            raise _ExternalResponseError("campo obrigatório title ausente")
    else:
        title = _bounded_str(title_value, 500) or "Sem título"
    duration = data.get("duration")
    duration_seconds: float | None = None
    if isinstance(duration, (int, float)) and not isinstance(duration, bool) and duration >= 0:
        try:
            duration_seconds = float(duration)
        except (OverflowError, ValueError) as exc:
            raise _ExternalResponseError(str(exc)) from exc
    channel = data.get("channel_id")
    channel_external_id: str | None = None
    if isinstance(channel, str) and channel.strip():
        channel_external_id = _bounded_str(channel, 200)
    upload = data.get("upload_date") or data.get("release_date")
    upload_d = _parse_date(upload) if isinstance(upload, str) else None
    availability = {
        "public": Availability.PUBLIC,
        "private": Availability.PRIVATE,
        "unavailable": Availability.UNAVAILABLE,
        "unlisted": Availability.UNLISTED,
        "premium_only": Availability.PREMIUM_ONLY,
        "subscriber_only": Availability.SUBSCRIBER_ONLY,
        "needs_auth": Availability.NEEDS_AUTH,
    }.get(availability_raw, Availability.UNKNOWN)
    url = data.get("url") or data.get("webpage_url")
    if isinstance(url, str) and len(url) > 2_048:
        url = url[:2_048]
    if not isinstance(url, str) or not url:
        url = f"https://www.youtube.com/watch?v={raw_id}"
    return SourceItem(
        video_id=raw_id,
        title=title,
        position=position,
        upload_date=upload_d,
        duration_seconds=duration_seconds,
        availability=availability,
        channel_external_id=channel_external_id,
        url=url,
        local_state=LocalItemState.ANALYZED,
    )


def _bounded_str(value: object, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = " ".join(value.split())
    if not normalized:
        return None
    return normalized if len(normalized) <= limit else f"{normalized[: limit - 3].rstrip()}..."


def _parse_date(value: str) -> date | None:
    if not _DATE.fullmatch(value):
        return None
    try:
        return date(int(value[:4]), int(value[4:6]), int(value[6:]))
    except ValueError:
        return None


def _classify_failure(detail: str) -> tuple[SourceAnalysisErrorCode, str]:
    lowered = detail.lower()
    if "no module named yt_dlp" in lowered:
        return (
            SourceAnalysisErrorCode.TOOL_MISSING,
            "O yt-dlp não está disponível nesta instalação.",
        )
    if "unsupported python version" in lowered or ("version" in lowered and "required" in lowered):
        return SourceAnalysisErrorCode.TOOL_INCOMPATIBLE, "A versão do yt-dlp é incompatível."
    if "private" in lowered and "playlist" in lowered:
        return SourceAnalysisErrorCode.PRIVATE, "Esta playlist é privada."
    if "not available in your country" in lowered:
        return (
            SourceAnalysisErrorCode.REGION_BLOCKED,
            "Esta origem não está disponível nesta região.",
        )
    if "members-only" in lowered or "members only" in lowered or "sign in" in lowered:
        return SourceAnalysisErrorCode.RESTRICTED, "Esta origem possui uma restrição não suportada."
    if "video unavailable" in lowered or "playlist does not exist" in lowered:
        return (
            SourceAnalysisErrorCode.NOT_FOUND,
            "A origem não existe, foi removida ou está indisponível.",
        )
    if any(
        term in lowered
        for term in (
            "dns",
            "network",
            "connection",
            "timed out",
            "name resolution",
            "no route to host",
        )
    ):
        return (
            SourceAnalysisErrorCode.NETWORK,
            "Não foi possível acessar o YouTube. Verifique a conexão.",
        )
    return (
        SourceAnalysisErrorCode.PROCESS_FAILED,
        "O yt-dlp não conseguiu analisar esta origem.",
    )


def _signal_process_tree(process: subprocess.Popen[bytes], sig: int) -> None:
    pid = getattr(process, "pid", None)
    if os.name == "posix" and isinstance(pid, int):
        with suppress(ProcessLookupError):
            _kill_process_group(pid, sig)
        return
    if process.poll() is None:
        process.kill()


def _kill_process_group(pid: int, sig: int) -> None:
    killpg = getattr(os, "killpg", None)
    if callable(killpg):
        killpg(pid, sig)


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"constante JSON não permitida: {value}")

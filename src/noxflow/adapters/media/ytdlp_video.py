from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import threading
from contextlib import suppress
from datetime import date
from typing import Any, BinaryIO

from noxflow.adapters.media.owned_subprocess import (
    release_owned_process,
    signal_owned_process_tree,
    spawn_owned_process,
)
from noxflow.adapters.media.ytdlp_command import ytdlp_command
from noxflow.adapters.media.ytdlp_payload_cache import YtDlpPayloadCache
from noxflow.domain.errors import ValidationError
from noxflow.domain.sanitization import sanitize_technical_text
from noxflow.domain.video import (
    Availability,
    LiveStatus,
    VideoAnalysisError,
    VideoAnalysisErrorCode,
    VideoMetadata,
    VideoUrl,
)

_MAX_STDOUT = 8 * 1024 * 1024
_MAX_STDERR = 4096
_FORCE_KILL_SIGNAL = int(getattr(signal, "SIGKILL", 9))


class YtDlpVideoAnalyzer:
    def __init__(
        self,
        *,
        timeout_seconds: float = 60.0,
        payload_cache: YtDlpPayloadCache | None = None,
    ) -> None:
        self.timeout_seconds = timeout_seconds
        self._payload_cache = payload_cache
        self._process: subprocess.Popen[bytes] | None = None
        self._cancelled = threading.Event()
        self._lock = threading.Lock()

    def prepare(self) -> None:
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                raise VideoAnalysisError(
                    VideoAnalysisErrorCode.INTERNAL,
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

    def extract(self, url: VideoUrl) -> VideoMetadata:
        args = [
            *ytdlp_command(),
            "--ignore-config",
            "--no-plugin-dirs",
            "--no-cache-dir",
            "--no-js-runtimes",
            "--no-remote-components",
            "--skip-download",
            "--no-playlist",
            "--dump-single-json",
            "--quiet",
            "--no-warnings",
            url.normalized,
        ]
        try:
            process = spawn_owned_process(args)
            with self._lock:
                self._process = process
            if self._cancelled.is_set():
                _signal_process_tree(process, signal.SIGTERM)
            stdout, stderr, output_exceeded = self._capture(process)
        except FileNotFoundError as exc:
            raise VideoAnalysisError(
                VideoAnalysisErrorCode.TOOL_MISSING,
                "O yt-dlp não está disponível nesta instalação.",
            ) from exc
        except OSError as exc:
            raise VideoAnalysisError(
                VideoAnalysisErrorCode.PROCESS_FAILED,
                "Não foi possível iniciar o yt-dlp.",
                technical_detail=sanitize_technical_text(str(exc)),
            ) from exc
        except subprocess.TimeoutExpired as exc:
            self.cancel()
            with suppress(subprocess.TimeoutExpired):
                process.wait(timeout=2)
            if process.poll() is None:
                _signal_process_tree(process, _FORCE_KILL_SIGNAL)
            raise VideoAnalysisError(
                VideoAnalysisErrorCode.TIMEOUT,
                "A análise excedeu o tempo limite. Tente novamente.",
            ) from exc
        finally:
            with self._lock:
                self._process = None
            if "process" in locals():
                release_owned_process(process)
        if self._cancelled.is_set():
            raise VideoAnalysisError(
                VideoAnalysisErrorCode.CANCELLED,
                "A análise foi cancelada.",
            )
        if output_exceeded:
            raise VideoAnalysisError(
                VideoAnalysisErrorCode.OUTPUT_LIMIT,
                "A resposta externa excedeu o limite de segurança.",
            )
        if process.returncode != 0:
            detail = sanitize_technical_text(stderr[:_MAX_STDERR].decode("utf-8", errors="replace"))
            code, message = _classify_failure(detail)
            raise VideoAnalysisError(code, message, technical_detail=detail or None)
        try:
            payload = json.loads(
                stdout.decode("utf-8", errors="replace"),
                parse_constant=_reject_json_constant,
            )
        except (json.JSONDecodeError, ValueError) as exc:
            raise _invalid_response("JSON do yt-dlp inválido") from exc
        if not isinstance(payload, dict):
            raise _invalid_response("JSON do yt-dlp não é um objeto")
        returned = _optional_str(payload.get("id")) or ""
        if returned != url.video_id:
            raise _invalid_response("ID retornado não corresponde à URL")
        try:
            metadata = _metadata(payload, url)
        except (OverflowError, ValidationError) as exc:
            raise _invalid_response(str(exc)) from exc
        if self._payload_cache is not None:
            self._payload_cache.put(url.video_id, payload)
        if self._cancelled.is_set():
            raise VideoAnalysisError(
                VideoAnalysisErrorCode.CANCELLED,
                "A análise foi cancelada.",
            )
        return metadata

    def _capture(self, process: subprocess.Popen[bytes]) -> tuple[bytes, bytes, bool]:
        if process.stdout is None or process.stderr is None:
            raise VideoAnalysisError(
                VideoAnalysisErrorCode.INTERNAL,
                "Não foi possível capturar a resposta do yt-dlp.",
            )
        stdout = bytearray()
        stderr = bytearray()
        output_exceeded = threading.Event()
        readers = (
            threading.Thread(
                target=_drain,
                args=(process.stdout, stdout, _MAX_STDOUT, output_exceeded, process),
                name="noxflow-ytdlp-stdout",
            ),
            threading.Thread(
                target=_drain,
                args=(process.stderr, stderr, _MAX_STDERR, None, process),
                name="noxflow-ytdlp-stderr",
            ),
        )
        for reader in readers:
            reader.start()
        try:
            process.wait(timeout=self.timeout_seconds)
        except subprocess.TimeoutExpired:
            _signal_process_tree(process, signal.SIGTERM)
            raise
        finally:
            for reader in readers:
                reader.join(timeout=0.25)
            if any(reader.is_alive() for reader in readers):
                _signal_process_tree(process, _FORCE_KILL_SIGNAL)
                for reader in readers:
                    reader.join(timeout=2)
        return bytes(stdout), bytes(stderr), output_exceeded.is_set()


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


def _signal_process_tree(process: subprocess.Popen[bytes], sig: int) -> None:
    signal_owned_process_tree(process, sig)


def _kill_process_group(pid: int, sig: int) -> None:
    killpg = getattr(os, "killpg", None)
    if callable(killpg):
        killpg(pid, sig)


def _invalid_response(detail: str) -> VideoAnalysisError:
    return VideoAnalysisError(
        VideoAnalysisErrorCode.INVALID_RESPONSE,
        "O yt-dlp retornou uma resposta inválida.",
        technical_detail=detail,
    )


def _classify_failure(detail: str) -> tuple[VideoAnalysisErrorCode, str]:
    lowered = detail.lower()
    if "no module named yt_dlp" in lowered:
        return VideoAnalysisErrorCode.TOOL_MISSING, "O yt-dlp não está disponível nesta instalação."
    if "unsupported python version" in lowered or ("version" in lowered and "required" in lowered):
        return VideoAnalysisErrorCode.TOOL_INCOMPATIBLE, "A versão do yt-dlp é incompatível."
    if "private video" in lowered:
        return VideoAnalysisErrorCode.PRIVATE, "Este vídeo é privado."
    if "not available in your country" in lowered or ("geo" in lowered and "blocked" in lowered):
        return VideoAnalysisErrorCode.REGION_BLOCKED, "Este vídeo não está disponível nesta região."
    if (
        "members-only" in lowered
        or "members only" in lowered
        or "sign in to confirm your age" in lowered
        or ("age" in lowered and ("confirm" in lowered or "restricted" in lowered))
    ):
        return VideoAnalysisErrorCode.RESTRICTED, "Este vídeo possui uma restrição não suportada."
    if "video unavailable" in lowered or "removed" in lowered:
        return (
            VideoAnalysisErrorCode.NOT_FOUND,
            "O vídeo não existe, foi removido ou está indisponível.",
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
            VideoAnalysisErrorCode.NETWORK,
            "Não foi possível acessar o YouTube. Verifique a conexão.",
        )
    return VideoAnalysisErrorCode.PROCESS_FAILED, "O yt-dlp não conseguiu analisar este vídeo."


def _metadata(data: dict[str, Any], requested_url: VideoUrl) -> VideoMetadata:
    title = _bounded_str(data.get("title"), 500)
    if not title:
        raise _invalid_response("campo obrigatório title ausente")
    availability = {
        "public": Availability.PUBLIC,
        "private": Availability.PRIVATE,
        "unavailable": Availability.UNAVAILABLE,
        "unlisted": Availability.UNLISTED,
        "premium_only": Availability.PREMIUM_ONLY,
        "subscriber_only": Availability.SUBSCRIBER_ONLY,
        "needs_auth": Availability.NEEDS_AUTH,
    }.get(str(data.get("availability", "")).lower(), Availability.UNKNOWN)
    warning = _bounded_str(data.get("availability_reason"), 500) or {
        Availability.UNLISTED: "Vídeo não listado.",
        Availability.PREMIUM_ONLY: "Conteúdo disponível somente para assinantes Premium.",
        Availability.SUBSCRIBER_ONLY: "Conteúdo disponível somente para membros do canal.",
        Availability.NEEDS_AUTH: "O conteúdo exige autenticação, não suportada nesta etapa.",
    }.get(availability)
    live = {
        "is_live": LiveStatus.IS_LIVE,
        "is_upcoming": LiveStatus.UPCOMING,
        "upcoming": LiveStatus.UPCOMING,
        "post_live": LiveStatus.COMPLETED,
        "was_live": LiveStatus.COMPLETED,
    }.get(str(data.get("live_status", "")).lower(), LiveStatus.NONE)
    duration = data.get("duration")
    views = data.get("view_count")
    description = _bounded_str(data.get("description"), 4_000)
    return VideoMetadata(
        video_id=str(data["id"]),
        title=title,
        channel=_bounded_str(data.get("channel") or data.get("uploader"), 300),
        channel_id=_bounded_str(data.get("channel_id") or data.get("uploader_id"), 200),
        duration_seconds=(
            float(duration)
            if isinstance(duration, (int, float)) and not isinstance(duration, bool)
            else None
        ),
        upload_date=_upload_date(data.get("upload_date") or data.get("release_date")),
        description=description,
        view_count=(
            views if isinstance(views, int) and not isinstance(views, bool) and views >= 0 else None
        ),
        availability=availability,
        live_status=live,
        webpage_url=requested_url.normalized,
        thumbnail_url=_bounded_str(data.get("thumbnail"), 2_048),
        warning=warning,
    )


def _optional_str(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _bounded_str(value: object, limit: int) -> str | None:
    text = _optional_str(value)
    if text is None:
        return None
    normalized = " ".join(text.split())
    if not normalized:
        return None
    return normalized if len(normalized) <= limit else f"{normalized[: limit - 3].rstrip()}..."


def _upload_date(value: object) -> date | None:
    if not isinstance(value, str) or not re.fullmatch(r"\d{8}", value):
        return None
    try:
        return date(int(value[:4]), int(value[4:6]), int(value[6:]))
    except ValueError:
        return None


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"constante JSON não permitida: {value}")

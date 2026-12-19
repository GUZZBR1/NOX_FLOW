"""Busca textual de músicas via yt-dlp (`ytsearchN:`), sem baixar mídia."""

from __future__ import annotations

import json
import math
import re
import signal
import subprocess
from contextlib import suppress
from typing import NoReturn

from noxflow.adapters.media.owned_subprocess import (
    release_owned_process,
    signal_owned_process_tree,
    spawn_owned_process,
)
from noxflow.adapters.media.ytdlp_command import ytdlp_command
from noxflow.domain.errors import ValidationError
from noxflow.domain.music import (
    MAX_CHANNEL_CHARS,
    MAX_SEARCH_RESULTS,
    MAX_TITLE_CHARS,
    MusicSearchError,
    MusicSearchErrorCode,
    SongCandidate,
    normalize_query,
)
from noxflow.domain.sanitization import sanitize_technical_text

_MAX_STDOUT = 4 * 1024 * 1024
_MAX_STDERR = 4096
_FORCE_KILL_SIGNAL = int(getattr(signal, "SIGKILL", 9))
_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")


class YtDlpMusicSearch:
    """Return ranked-input candidates for a free-text song query, in YouTube's order."""

    def __init__(self, *, timeout_seconds: float = 60.0) -> None:
        if timeout_seconds <= 0:
            raise ValueError("timeout deve ser positivo")
        self._timeout = timeout_seconds

    def search(self, query: str, *, limit: int) -> tuple[SongCandidate, ...]:
        if isinstance(limit, bool) or not 1 <= limit <= MAX_SEARCH_RESULTS:
            raise ValueError("limite de busca inválido")
        selector = f"ytsearch{limit}:{normalize_query(query)}"
        args = [
            *ytdlp_command(),
            "--ignore-config",
            "--no-plugin-dirs",
            "--no-cache-dir",
            "--no-js-runtimes",
            "--no-remote-components",
            "--flat-playlist",
            "--skip-download",
            "--dump-single-json",
            "--quiet",
            "--no-warnings",
            selector,
        ]
        try:
            process = spawn_owned_process(args)
        except FileNotFoundError as exc:
            raise MusicSearchError(
                MusicSearchErrorCode.TOOL_MISSING,
                "O yt-dlp não está disponível nesta instalação.",
            ) from exc
        except OSError as exc:
            raise MusicSearchError(
                MusicSearchErrorCode.PROCESS_FAILED,
                "Não foi possível iniciar o yt-dlp.",
                technical_detail=sanitize_technical_text(str(exc)),
            ) from exc
        try:
            stdout, stderr = process.communicate(timeout=self._timeout)
        except subprocess.TimeoutExpired as exc:
            signal_owned_process_tree(process, _FORCE_KILL_SIGNAL)
            with suppress(subprocess.TimeoutExpired, OSError):
                process.communicate(timeout=5)
            raise MusicSearchError(
                MusicSearchErrorCode.TIMEOUT,
                "A busca excedeu o tempo limite. Tente novamente.",
            ) from exc
        finally:
            release_owned_process(process)
        if len(stdout) > _MAX_STDOUT:
            raise MusicSearchError(
                MusicSearchErrorCode.OUTPUT_LIMIT,
                "A resposta da busca excedeu o limite de segurança.",
            )
        if process.returncode != 0:
            detail = sanitize_technical_text(stderr[:_MAX_STDERR].decode("utf-8", errors="replace"))
            code, message = _classify_failure(detail)
            raise MusicSearchError(code, message, technical_detail=detail or None)
        try:
            payload = json.loads(
                stdout.decode("utf-8", errors="replace"),
                parse_constant=_reject_json_constant,
            )
        except (json.JSONDecodeError, ValueError) as exc:
            raise MusicSearchError(
                MusicSearchErrorCode.INVALID_RESPONSE,
                "A busca retornou dados inválidos.",
            ) from exc
        return parse_search_payload(payload, limit)


def parse_search_payload(payload: object, limit: int) -> tuple[SongCandidate, ...]:
    """Convert yt-dlp's flat search JSON into candidates, skipping malformed entries."""

    if not isinstance(payload, dict):
        raise MusicSearchError(
            MusicSearchErrorCode.INVALID_RESPONSE,
            "A busca retornou dados inválidos.",
        )
    entries = payload.get("entries")
    if not isinstance(entries, list):
        raise MusicSearchError(
            MusicSearchErrorCode.INVALID_RESPONSE,
            "A busca não retornou uma lista de resultados.",
        )
    candidates: list[SongCandidate] = []
    seen: set[str] = set()
    for position, raw in enumerate(entries):
        if len(candidates) >= limit:
            break
        candidate = _candidate(raw, position)
        if candidate is None or candidate.video_id in seen:
            continue
        seen.add(candidate.video_id)
        candidates.append(candidate)
    return tuple(candidates)


def _candidate(raw: object, position: int) -> SongCandidate | None:
    if not isinstance(raw, dict):
        return None
    video_id = raw.get("id")
    title = _text(raw.get("title"), MAX_TITLE_CHARS)
    if not isinstance(video_id, str) or title is None:
        return None
    channel = _text(raw.get("channel") or raw.get("uploader"), MAX_CHANNEL_CHARS)
    try:
        return SongCandidate(
            video_id=video_id,
            title=title,
            channel=channel,
            duration_seconds=_duration(raw.get("duration")),
            position=position,
        )
    except ValidationError:
        return None


def _text(value: object, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    cleaned = " ".join(_CONTROL_CHARS.sub(" ", value).split())
    if not cleaned:
        return None
    return cleaned[:limit]


def _duration(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    if not math.isfinite(number) or number < 0:
        return None
    return number


def _classify_failure(detail: str) -> tuple[MusicSearchErrorCode, str]:
    lowered = detail.casefold()
    network_markers = (
        "unable to download",
        "temporary failure",
        "name or service not known",
        "timed out",
        "connection",
        "network",
    )
    if any(marker in lowered for marker in network_markers):
        return (
            MusicSearchErrorCode.NETWORK,
            "Não foi possível conectar ao YouTube para buscar a música. Verifique a conexão.",
        )
    return MusicSearchErrorCode.PROCESS_FAILED, "A busca de músicas falhou no yt-dlp."


def _reject_json_constant(value: str) -> NoReturn:
    raise ValueError(f"constante JSON não permitida: {value}")

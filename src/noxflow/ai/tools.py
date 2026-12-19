"""Ferramentas MCP do módulo de música. Handlers recebem argumentos já decodificados e devolvem
JSON simples; caminhos devolvidos ficam sempre dentro da pasta de resultados do NoxFlow."""

from __future__ import annotations

from collections.abc import Mapping
from functools import partial
from pathlib import Path
from typing import Any

from noxflow.ai.mcp import ToolInputError, ToolSpec
from noxflow.application.music import (
    MAX_URL_CHARS,
    MusicService,
    SongDownloadResult,
    SongRequest,
)
from noxflow.domain.media import MP3Bitrate
from noxflow.domain.music import (
    MAX_ATTEMPTS,
    MAX_QUERY_CHARS,
    MAX_SEARCH_RESULTS,
    RankedSong,
)

SUPPORTED_BITRATES = tuple(int(bitrate) for bitrate in MP3Bitrate)
DEFAULT_SEARCH_LIMIT = 5
DEFAULT_ATTEMPTS = 3

_SEARCH_ARGUMENTS = frozenset({"query", "limit"})
_DOWNLOAD_ARGUMENTS = frozenset({"query", "url", "bitrate", "attempts"})


def build_tools(service: MusicService, results_root: Path) -> tuple[ToolSpec, ...]:
    return (
        ToolSpec(
            name="search_song",
            description=(
                "Search YouTube for a song by name and return ranked candidates with video id, "
                "title, channel, duration, score and the reasons for the score. Read-only: "
                "downloads nothing. Use it to inspect options before download_song."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": MAX_QUERY_CHARS,
                        "description": (
                            "Song name, optionally with artist, e.g. 'Queen Bohemian Rhapsody'."
                        ),
                    },
                    "limit": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_SEARCH_RESULTS,
                        "default": DEFAULT_SEARCH_LIMIT,
                    },
                },
                "required": ["query"],
                "additionalProperties": False,
            },
            handler=partial(_search_song, service),
            annotations={"readOnlyHint": True, "openWorldHint": True},
        ),
        ToolSpec(
            name="download_song",
            description=(
                "Download a song as a verified MP3 into the NoxFlow results folder. Pass 'query' "
                "(a song name) or 'url' (a YouTube video URL). The best-ranked candidate is tried "
                "first; if it fails for video-specific reasons the next one is used. Only the "
                "audio stream is fetched, encoded with FFmpeg at the requested bitrate with cover "
                "and tags, and published only after ffprobe verification. A song already "
                "downloaded at that bitrate is returned without downloading again. Returns the "
                "absolute file_path."
            ),
            input_schema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": MAX_QUERY_CHARS,
                    },
                    "url": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": MAX_URL_CHARS,
                        "description": "Single YouTube video URL (not playlist or channel).",
                    },
                    "bitrate": {
                        "type": "integer",
                        "enum": list(SUPPORTED_BITRATES),
                        "default": int(MP3Bitrate.KBPS_320),
                    },
                    "attempts": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": MAX_ATTEMPTS,
                        "default": DEFAULT_ATTEMPTS,
                    },
                },
                "anyOf": [{"required": ["query"]}, {"required": ["url"]}],
                "additionalProperties": False,
            },
            handler=partial(_download_song, service, results_root),
            annotations={
                "readOnlyHint": False,
                "destructiveHint": False,
                "idempotentHint": True,
                "openWorldHint": True,
            },
        ),
    )


def _search_song(service: MusicService, arguments: Mapping[str, Any]) -> dict[str, Any]:
    _reject_unknown(arguments, _SEARCH_ARGUMENTS)
    query = _required_text(arguments, "query", MAX_QUERY_CHARS)
    limit = _integer(arguments, "limit", DEFAULT_SEARCH_LIMIT, 1, MAX_SEARCH_RESULTS)
    ranked = service.search(query, limit=limit)
    return {
        "query": query,
        "count": len(ranked),
        "results": [_candidate_payload(rank, song) for rank, song in enumerate(ranked, start=1)],
    }


def _download_song(
    service: MusicService,
    results_root: Path,
    arguments: Mapping[str, Any],
) -> dict[str, Any]:
    _reject_unknown(arguments, _DOWNLOAD_ARGUMENTS)
    request = SongRequest(
        query=_optional_text(arguments, "query", MAX_QUERY_CHARS),
        url=_optional_text(arguments, "url", MAX_URL_CHARS),
        bitrate=_bitrate(arguments.get("bitrate", int(MP3Bitrate.KBPS_320))),
        attempts=_integer(arguments, "attempts", DEFAULT_ATTEMPTS, 1, MAX_ATTEMPTS),
    )
    return _download_payload(service.download(request), results_root)


def _candidate_payload(rank: int, song: RankedSong) -> dict[str, Any]:
    candidate = song.candidate
    return {
        "rank": rank,
        "video_id": candidate.video_id,
        "title": candidate.title,
        "channel": candidate.channel,
        "duration_seconds": candidate.duration_seconds,
        "url": candidate.watch_url,
        "score": song.score,
        "reasons": list(song.reasons),
    }


def _download_payload(result: SongDownloadResult, results_root: Path) -> dict[str, Any]:
    relative = result.relative_path
    return {
        "status": result.status.value,
        "message": result.message,
        "video_id": result.video_id,
        "title": result.title,
        "channel": result.channel,
        "duration_seconds": result.duration_seconds,
        "source_url": result.source_url,
        "file_path": None if relative is None else str(results_root / relative),
        "bitrate_kbps": result.bitrate_kbps,
        "score": result.score,
        "reasons": list(result.reasons),
        "warnings": list(result.warnings),
        "attempts": [
            {
                "video_id": attempt.video_id,
                "title": attempt.title,
                "error_code": attempt.error_code,
                "message": attempt.message,
                "technical_detail": attempt.technical_detail,
            }
            for attempt in result.attempts
        ],
    }


def _reject_unknown(arguments: Mapping[str, Any], allowed: frozenset[str]) -> None:
    unknown = sorted(str(key) for key in arguments if key not in allowed)
    if unknown:
        raise ToolInputError(f"Argumentos desconhecidos: {', '.join(unknown)}.")


def _required_text(arguments: Mapping[str, Any], key: str, limit: int) -> str:
    value = _optional_text(arguments, key, limit)
    if value is None:
        raise ToolInputError(f"O argumento '{key}' é obrigatório.")
    return value


def _optional_text(arguments: Mapping[str, Any], key: str, limit: int) -> str | None:
    value = arguments.get(key)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ToolInputError(f"O argumento '{key}' deve ser texto.")
    stripped = value.strip()
    if not stripped:
        return None
    if len(stripped) > limit:
        raise ToolInputError(f"O argumento '{key}' excede {limit} caracteres.")
    return stripped


def _integer(arguments: Mapping[str, Any], key: str, default: int, low: int, high: int) -> int:
    value = arguments.get(key, default)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ToolInputError(f"O argumento '{key}' deve ser um número inteiro.")
    if not low <= value <= high:
        raise ToolInputError(f"O argumento '{key}' deve estar entre {low} e {high}.")
    return value


def _bitrate(value: object) -> MP3Bitrate:
    if isinstance(value, bool) or not isinstance(value, int) or value not in SUPPORTED_BITRATES:
        options = ", ".join(str(item) for item in SUPPORTED_BITRATES)
        raise ToolInputError(f"bitrate deve ser um de: {options}.")
    return MP3Bitrate(value)

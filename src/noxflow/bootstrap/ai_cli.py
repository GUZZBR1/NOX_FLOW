"""`noxflow-ai`: servidor MCP para agentes de IA e comandos JSON equivalentes às ferramentas."""

from __future__ import annotations

import argparse
import io
import json
import re
import sys
import threading
import time
from collections.abc import Mapping, Sequence
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from noxflow import __version__
from noxflow.adapters.filesystem.export_manifest import ExportManifest
from noxflow.adapters.filesystem.local_export_writer import LocalFolderWriter
from noxflow.adapters.filesystem.windows_export_writer import PowerShellWriter
from noxflow.ai.mcp import McpServer, ToolInputError, ToolSpec
from noxflow.ai.tools import DEFAULT_ATTEMPTS, DEFAULT_SEARCH_LIMIT, build_tools
from noxflow.application.export import (
    ExportWriterPort,
    plan_export,
    scan_local,
    verify_report,
)
from noxflow.bootstrap.console import print_json
from noxflow.bootstrap.error_reporting import log_exception_if_configured
from noxflow.bootstrap.music_ai import build_music_runtime
from noxflow.domain.errors import NoxFlowError
from noxflow.domain.media import MP3Bitrate

SERVER_INSTRUCTIONS = (
    "NoxFlow baixa músicas do YouTube como MP3 verificado (FFmpeg/ffprobe) na pasta de "
    "resultados do usuário. Use search_song para ver candidatos ranqueados e download_song para "
    "baixar; download_song devolve file_path absoluto. Baixe somente conteúdo que o usuário tem "
    "autorização para obter."
)

EXPORT_MANIFEST_NAME = "export_manifest.json"
_EXIT_OK = 0
_EXIT_NOT_OBTAINED = 1
_EXIT_ERROR = 2
_OBTAINED_STATUSES = frozenset({"completed", "duplicate"})


def main(argv: Sequence[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    serving = args.command == "serve"
    try:
        runtime = build_music_runtime()
    except Exception:
        log_exception_if_configured("Falha durante a inicialização do módulo de IA")
        _report_error(
            "Não foi possível iniciar o módulo de música. Verifique os diretórios e os logs.",
            to_stderr=serving,
        )
        return _EXIT_ERROR
    try:
        tools = {tool.name: tool for tool in build_tools(runtime.service, runtime.results_root)}
        if serving:
            _configure_utf8_streams()
            server = McpServer(
                tools.values(),
                name="noxflow",
                version=__version__,
                instructions=SERVER_INSTRUCTIONS,
            )
            server.serve(sys.stdin, sys.stdout)
            return _EXIT_OK
        if args.command == "export":
            return _run_export(args, runtime)
        return _run_command(args, tools, runtime.data_root)
    finally:
        runtime.close()


def _run_command(
    args: argparse.Namespace,
    tools: Mapping[str, ToolSpec],
    data_root: Path | None = None,
) -> int:
    if args.command == "batch":
        return _run_batch(args, tools, data_root)
    if args.command == "search":
        name = "search_song"
        arguments: dict[str, Any] = {"query": args.query, "limit": args.limit}
    else:
        name = "download_song"
        arguments = {"bitrate": args.bitrate, "attempts": args.attempts}
        if args.url is not None:
            arguments["url"] = args.url
        if args.query is not None:
            arguments["query"] = args.query
    try:
        payload = dict(tools[name].handler(arguments))
    except (ToolInputError, NoxFlowError) as error:
        message = getattr(error, "user_message", None) or str(error)
        _report_error(message, to_stderr=False)
        return _EXIT_ERROR
    except Exception:
        log_exception_if_configured("Falha durante a execução do módulo de IA")
        _report_error("Não foi possível concluir a operação. Consulte os logs.", to_stderr=False)
        return _EXIT_ERROR
    print_json(payload)
    if name == "download_song" and payload.get("status") not in _OBTAINED_STATUSES:
        return _EXIT_NOT_OBTAINED
    return _EXIT_OK


def _run_batch(
    args: argparse.Namespace,
    tools: Mapping[str, ToolSpec],
    data_root: Path | None = None,
) -> int:
    """Download many URLs in one process: the runtime starts once and songs run in parallel.

    Transient failures are retried, a "not a bot" block pauses every worker, duplicate video
    ids are skipped, and each finished item can be appended to ``--results`` as it completes.
    """

    urls, skipped = _dedupe_urls(_read_urls(Path(args.file)))
    exported_skipped = 0
    if args.skip_exported:
        if data_root is None:
            _report_error("Não foi possível localizar o registro de exportação.", to_stderr=False)
            return _EXIT_ERROR
        known = ExportManifest(data_root / EXPORT_MANIFEST_NAME).exported_ids(args.skip_exported)
        before = len(urls)
        urls = [url for url in urls if (_video_id_of(url) or url) not in known]
        exported_skipped = before - len(urls)
    if not urls:
        if exported_skipped or skipped:
            # Everything was already exported or repeated: nothing to do is still a success.
            print_json(
                {
                    "count": 0,
                    "obtained": 0,
                    "duplicates_skipped": skipped,
                    "already_exported_skipped": exported_skipped,
                    "results": [],
                }
            )
            return _EXIT_OK
        _report_error("O arquivo não contém URLs de vídeo.", to_stderr=False)
        return _EXIT_ERROR
    handler = tools["download_song"].handler
    gate = _BotGate()
    sink = _ResultSink(Path(args.results) if args.results else None)

    def run_one(url: str) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for attempt in range(args.retries + 1):
            gate.wait()
            result = _run_one_url(handler, url, args.bitrate)
            if result.get("status") in _OBTAINED_STATUSES or _is_unavailable(result):
                break
            if _is_bot_block(result):
                gate.trip()
            elif attempt < args.retries:
                time.sleep(min(5.0 * (attempt + 1), 30.0))
        sink.write(url, result)
        return result

    try:
        with ThreadPoolExecutor(
            max_workers=args.workers, thread_name_prefix="noxflow-batch"
        ) as pool:
            results = list(pool.map(run_one, urls))
    finally:
        sink.close()
    obtained = sum(1 for result in results if result.get("status") in _OBTAINED_STATUSES)
    print_json(
        {
            "count": len(results),
            "obtained": obtained,
            "duplicates_skipped": skipped,
            "already_exported_skipped": exported_skipped,
            "results": results,
        }
    )
    return _EXIT_OK if obtained == len(results) else _EXIT_NOT_OBTAINED


def _run_one_url(handler: Any, url: str, bitrate: int) -> dict[str, Any]:
    try:
        return dict(handler({"url": url, "bitrate": bitrate, "attempts": 1}))
    except (ToolInputError, NoxFlowError) as error:
        return {
            "status": "error",
            "url": url,
            "message": getattr(error, "user_message", None) or str(error),
            "technical_detail": getattr(error, "technical_detail", None),
        }
    except Exception:
        log_exception_if_configured("Falha durante o lote do módulo de IA")
        return {"status": "error", "url": url, "message": "Falha interna. Consulte os logs."}


def _is_unavailable(result: Mapping[str, Any]) -> bool:
    text = f"{result.get('message') or ''} {result.get('technical_detail') or ''}".casefold()
    markers = ("indisponível", "não existe", "not available", "music premium", "private video")
    return any(marker in text for marker in markers)


def _is_bot_block(result: Mapping[str, Any]) -> bool:
    text = f"{result.get('message') or ''} {result.get('technical_detail') or ''}".casefold()
    return "not a bot" in text or "confirm you" in text


class _BotGate:
    """Shared pause: when YouTube asks for a bot check, every worker waits before the next call."""

    _FIRST_PAUSE = 60.0
    _MAX_PAUSE = 900.0

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._until = 0.0
        self._pause = self._FIRST_PAUSE

    def wait(self) -> None:
        while True:
            with self._lock:
                remaining = self._until - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(remaining, 5.0))

    def trip(self) -> None:
        with self._lock:
            now = time.monotonic()
            if self._until > now:
                return
            self._until = now + self._pause
            self._pause = min(self._pause * 2, self._MAX_PAUSE)


class _ResultSink:
    """Appends one JSON line per finished URL, so progress survives an interruption."""

    def __init__(self, path: Path | None) -> None:
        self._lock = threading.Lock()
        self._handle = path.open("a", encoding="utf-8") if path is not None else None

    def close(self) -> None:
        if self._handle is not None:
            self._handle.close()
            self._handle = None

    def write(self, url: str, result: Mapping[str, Any]) -> None:
        if self._handle is None:
            return
        line = json.dumps({"url": url, **result}, ensure_ascii=False)
        with self._lock:
            self._handle.write(line + "\n")
            self._handle.flush()


_VIDEO_ID = re.compile(r"(?:[?&]v=|youtu\.be/)([A-Za-z0-9_-]{11})")


def _video_id_of(url: str) -> str | None:
    match = _VIDEO_ID.search(url)
    return match.group(1) if match else None


def _dedupe_urls(urls: list[str]) -> tuple[list[str], int]:
    seen: set[str] = set()
    kept: list[str] = []
    for url in urls:
        match = _VIDEO_ID.search(url)
        key = match.group(1) if match else url
        if key in seen:
            continue
        seen.add(key)
        kept.append(url)
    return kept, len(urls) - len(kept)


def _read_urls(path: Path) -> list[str]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="noxflow-ai",
        description="Módulo de música do NoxFlow para agentes de IA.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "serve",
        help="Inicia o servidor MCP por stdio (use em clientes como Claude Code).",
    )
    search = commands.add_parser("search", help="Lista candidatos ranqueados sem baixar.")
    search.add_argument("query", help="Nome da música, opcionalmente com artista.")
    search.add_argument("--limit", type=int, default=DEFAULT_SEARCH_LIMIT)
    download = commands.add_parser("download", help="Baixa a música como MP3 verificado.")
    download.add_argument("query", nargs="?", help="Nome da música, opcionalmente com artista.")
    download.add_argument("--url", help="URL de um único vídeo do YouTube.")
    download.add_argument(
        "--bitrate",
        type=int,
        choices=[int(bitrate) for bitrate in MP3Bitrate],
        default=int(MP3Bitrate.KBPS_320),
    )
    download.add_argument("--attempts", type=int, default=DEFAULT_ATTEMPTS)
    batch = commands.add_parser(
        "batch",
        help="Baixa várias URLs de um arquivo (uma por linha), em paralelo.",
    )
    batch.add_argument("file", help="Arquivo com uma URL de vídeo por linha; '#' comenta.")
    batch.add_argument(
        "--bitrate",
        type=int,
        choices=[int(bitrate) for bitrate in MP3Bitrate],
        default=int(MP3Bitrate.KBPS_320),
    )
    batch.add_argument("--workers", type=int, choices=[1, 2, 3, 4], default=4)
    batch.add_argument(
        "--retries",
        type=int,
        default=2,
        help="Novas tentativas por URL em falhas transitórias (padrão 2).",
    )
    batch.add_argument(
        "--results",
        help="Arquivo JSONL: uma linha por URL, gravada assim que termina.",
    )
    batch.add_argument(
        "--skip-exported",
        metavar="DESTINO",
        help="Pula vídeos já exportados para este destino (ex.: I:\\Músicas Mario).",
    )
    export = commands.add_parser(
        "export",
        help="Copia as músicas baixadas para um destino (ex.: pendrive), sem sobrescrever.",
    )
    export.add_argument("--dest", required=True, help="Pasta de destino, ex.: I:\\Músicas Mario.")
    export.add_argument("--dry-run", action="store_true", help="Só mostra o plano; não copia.")
    export.add_argument(
        "--include-exported",
        action="store_true",
        help="Não pula IDs já registrados como exportados para este destino.",
    )
    return parser


def _run_export(args: argparse.Namespace, runtime: Any) -> int:
    """Plan (and, unless --dry-run, copy) every downloaded song to the destination folder."""

    destination = str(args.dest)
    manifest = ExportManifest(runtime.data_root / EXPORT_MANIFEST_NAME)
    songs = scan_local(runtime.results_root)
    writer: ExportWriterPort = (
        PowerShellWriter(destination)
        if _is_windows_drive_path(destination) and _on_wsl()
        else LocalFolderWriter(Path(destination))
    )
    skip = set() if args.include_exported else manifest.exported_ids(destination)
    plan = plan_export(songs, writer.list_files().keys(), skip_ids=skip)
    summary: dict[str, Any] = {
        "destination": destination,
        "local_songs": len(songs),
        "to_copy": len(plan.items),
        "already_exported_skipped": len(plan.skipped_ids),
        "renamed_for_collision": list(plan.renamed),
    }
    if args.dry_run:
        summary["dry_run"] = True
        summary["names"] = [item.target_name for item in plan.items]
        print_json(summary)
        return _EXIT_OK
    sizes = writer.copy(plan.items) if plan.items else {}
    report = verify_report(plan, sizes)
    verified = {item.target_name: item for item in plan.items if item.target_name in report.copied}
    manifest.record(
        destination, [(item.video_id, name, item.size) for name, item in verified.items()]
    )
    summary.update(
        {
            "copied": len(report.copied),
            "failed": list(report.failed),
            "pendrive_files_after": len(writer.list_files()),
        }
    )
    print_json(summary)
    return _EXIT_OK if not report.failed else _EXIT_NOT_OBTAINED


def _is_windows_drive_path(path: str) -> bool:
    return len(path) >= 3 and path[1] == ":" and path[2] in ("\\", "/") and path[0].isalpha()


def _on_wsl() -> bool:
    try:
        return "microsoft" in Path("/proc/version").read_text(encoding="utf-8").lower()
    except OSError:
        return False


def _report_error(message: str, *, to_stderr: bool) -> None:
    if to_stderr:
        sys.stderr.write(f"noxflow-ai: {message}\n")
        return
    print_json({"status": "error", "message": message})


def _configure_utf8_streams() -> None:
    for stream in (sys.stdin, sys.stdout):
        if isinstance(stream, io.TextIOWrapper) and stream.encoding.lower() != "utf-8":
            stream.reconfigure(encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())

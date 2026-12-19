from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from noxflow.ai.mcp import ToolInputError, ToolSpec
from noxflow.bootstrap.ai_cli import _parser, _run_command
from noxflow.domain.errors import ValidationError
from noxflow.domain.media import MediaError, MediaErrorCode


def _tools(
    *,
    download_status: str = "completed",
    error: Exception | None = None,
) -> dict[str, ToolSpec]:
    return _recording_tools(download_status=download_status, error=error)[0]


def _recording_tools(
    *,
    download_status: str = "completed",
    error: Exception | None = None,
) -> tuple[dict[str, ToolSpec], dict[str, dict[str, Any]]]:
    seen: dict[str, dict[str, Any]] = {}

    def search(arguments: Any) -> dict[str, Any]:
        if error is not None:
            raise error
        seen["search_song"] = dict(arguments)
        return {"query": arguments["query"], "count": 0, "results": []}

    def download(arguments: Any) -> dict[str, Any]:
        if error is not None:
            raise error
        seen["download_song"] = dict(arguments)
        return {"status": download_status, "message": "m", "file_path": None}

    tools = (
        ToolSpec("search_song", "x", {"type": "object"}, search),
        ToolSpec("download_song", "x", {"type": "object"}, download),
    )
    return {tool.name: tool for tool in tools}, seen


def test_search_command_prints_payload_and_exits_zero(capsys: pytest.CaptureFixture[str]) -> None:
    args = _parser().parse_args(["search", "Queen Bohemian", "--limit", "2"])
    assert _run_command(args, _tools()) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload == {"query": "Queen Bohemian", "count": 0, "results": []}


@pytest.mark.parametrize(
    ("status", "exit_code"),
    [("completed", 0), ("duplicate", 0), ("failed", 1), ("cancelled", 1)],
)
def test_download_exit_code_reflects_whether_a_song_was_obtained(
    capsys: pytest.CaptureFixture[str],
    status: str,
    exit_code: int,
) -> None:
    args = _parser().parse_args(["download", "Queen", "--bitrate", "128", "--attempts", "2"])
    tools = _tools(download_status=status)
    assert _run_command(args, tools) == exit_code
    assert json.loads(capsys.readouterr().out)["status"] == status


def test_download_forwards_url_and_defaults_to_320_kbps_and_three_attempts() -> None:
    tools, seen = _recording_tools()
    args = _parser().parse_args(["download", "--url", "https://www.youtube.com/watch?v=x"])
    _run_command(args, tools)
    assert seen["download_song"] == {
        "url": "https://www.youtube.com/watch?v=x",
        "bitrate": 320,
        "attempts": 3,
    }


def test_search_forwards_limit_as_integer() -> None:
    tools, seen = _recording_tools()
    _run_command(_parser().parse_args(["search", "Tema", "--limit", "7"]), tools)
    assert seen["search_song"] == {"query": "Tema", "limit": 7}


def test_tool_input_error_is_reported_as_json_with_exit_two(
    capsys: pytest.CaptureFixture[str],
) -> None:
    args = _parser().parse_args(["search", "x"])
    assert _run_command(args, _tools(error=ToolInputError("limite inválido"))) == 2
    assert json.loads(capsys.readouterr().out) == {"status": "error", "message": "limite inválido"}


def test_domain_error_uses_user_message(capsys: pytest.CaptureFixture[str]) -> None:
    args = _parser().parse_args(["download"])
    error = ValidationError("Informe o nome da música ou a URL do vídeo.")
    assert _run_command(args, _tools(error=error)) == 2
    assert json.loads(capsys.readouterr().out)["message"] == (
        "Informe o nome da música ou a URL do vídeo."
    )


def test_media_error_message_is_surfaced_without_traceback(
    capsys: pytest.CaptureFixture[str],
) -> None:
    args = _parser().parse_args(["search", "x"])
    error = MediaError(MediaErrorCode.DOWNLOAD_FAILED, "Falha controlada.")
    assert _run_command(args, _tools(error=error)) == 2
    assert json.loads(capsys.readouterr().out)["message"] == "Falha controlada."


def test_parser_rejects_bitrates_outside_the_product_profiles() -> None:
    with pytest.raises(SystemExit):
        _parser().parse_args(["download", "Queen", "--bitrate", "999"])


def test_parser_requires_a_subcommand() -> None:
    with pytest.raises(SystemExit):
        _parser().parse_args([])


def test_batch_runs_every_url_and_reports_per_item(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from noxflow.bootstrap.ai_cli import _run_batch

    urls_file = tmp_path / "urls.txt"
    urls_file.write_text(
        "# playlist de teste\nhttps://www.youtube.com/watch?v=AAAAAAAAAAA\n\n"
        "https://www.youtube.com/watch?v=BBBBBBBBBBB\n",
        encoding="utf-8",
    )
    seen: list[dict[str, Any]] = []

    def download(arguments: Any) -> dict[str, Any]:
        seen.append(dict(arguments))
        if arguments["url"].endswith("BBBBBBBBBBB"):
            raise ToolInputError("URL inválida.")
        return {"status": "completed", "url": arguments["url"]}

    tools = {"download_song": ToolSpec("download_song", "x", {"type": "object"}, download)}
    args = _parser().parse_args(["batch", str(urls_file), "--workers", "2", "--retries", "0"])

    assert _run_batch(args, tools) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 2
    assert payload["obtained"] == 1
    assert [item["status"] for item in payload["results"]] == ["completed", "error"]
    assert all(call["attempts"] == 1 and call["bitrate"] == 320 for call in seen)


def test_batch_rejects_empty_file(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from noxflow.bootstrap.ai_cli import _run_batch

    empty = tmp_path / "vazio.txt"
    empty.write_text("# só comentário\n", encoding="utf-8")
    args = _parser().parse_args(["batch", str(empty)])
    assert _run_batch(args, {}) == 2
    assert json.loads(capsys.readouterr().out)["status"] == "error"


def test_version_probe_is_cached_per_binary(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from noxflow.adapters.media import ffmpeg as ffmpeg_module
    from noxflow.adapters.media.ffmpeg import FFmpegMediaProcessor
    from noxflow.domain.media import MediaErrorCode

    ffmpeg_module._VERSION_CACHE.clear()
    processor = FFmpegMediaProcessor()
    calls: list[list[str]] = []

    def fake_run(args: list[str], **kwargs: object) -> bytes:
        calls.append(args)
        return b"ffmpeg version 6.1.1 Copyright\n"

    monkeypatch.setattr(processor, "_run", fake_run)
    binary = tmp_path / "ffmpeg"
    first = processor._tool_version(binary, "ffmpeg", MediaErrorCode.FFMPEG_FAILED)
    second = processor._tool_version(binary, "ffmpeg", MediaErrorCode.FFMPEG_FAILED)

    assert first == second
    assert len(calls) == 1
    ffmpeg_module._VERSION_CACHE.clear()


def test_batch_retries_transient_failures_then_succeeds(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import time as real_time
    import types

    import noxflow.bootstrap.ai_cli as cli
    from noxflow.bootstrap.ai_cli import _run_batch

    monkeypatch.setattr(
        cli, "time", types.SimpleNamespace(sleep=lambda s: None, monotonic=real_time.monotonic)
    )

    urls_file = tmp_path / "urls.txt"
    urls_file.write_text("https://www.youtube.com/watch?v=AAAAAAAAAAA\n", encoding="utf-8")
    calls: list[int] = []

    def download(arguments: Any) -> dict[str, Any]:
        calls.append(1)
        if len(calls) < 3:
            return {"status": "failed", "message": "O vídeo não pôde ser baixado."}
        return {"status": "completed", "message": "ok"}

    tools = {"download_song": ToolSpec("download_song", "x", {"type": "object"}, download)}
    args = _parser().parse_args(["batch", str(urls_file), "--retries", "2"])
    assert _run_batch(args, tools) == 0
    assert len(calls) == 3


def test_batch_does_not_retry_unavailable_videos(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from noxflow.bootstrap.ai_cli import _run_batch

    urls_file = tmp_path / "urls.txt"
    urls_file.write_text("https://www.youtube.com/watch?v=AAAAAAAAAAA\n", encoding="utf-8")
    calls: list[int] = []

    def download(arguments: Any) -> dict[str, Any]:
        calls.append(1)
        return {
            "status": "error",
            "message": "O vídeo não existe, foi removido ou está indisponível.",
        }

    tools = {"download_song": ToolSpec("download_song", "x", {"type": "object"}, download)}
    args = _parser().parse_args(["batch", str(urls_file), "--retries", "3"])
    assert _run_batch(args, tools) == 1
    assert len(calls) == 1


def test_batch_skips_duplicate_video_ids_and_writes_one_line_per_item(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    from noxflow.bootstrap.ai_cli import _run_batch

    urls_file = tmp_path / "urls.txt"
    urls_file.write_text(
        "https://www.youtube.com/watch?v=AAAAAAAAAAA\n"
        "https://youtu.be/AAAAAAAAAAA\n"
        "https://www.youtube.com/watch?v=BBBBBBBBBBB&list=PL123\n",
        encoding="utf-8",
    )
    results_file = tmp_path / "resultados.jsonl"

    def download(arguments: Any) -> dict[str, Any]:
        return {"status": "completed", "message": "ok", "video_id": arguments["url"][-11:]}

    tools = {"download_song": ToolSpec("download_song", "x", {"type": "object"}, download)}
    args = _parser().parse_args(
        ["batch", str(urls_file), "--retries", "0", "--results", str(results_file)]
    )
    assert _run_batch(args, tools) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["count"] == 2
    assert payload["duplicates_skipped"] == 1
    lines = [json.loads(line) for line in results_file.read_text(encoding="utf-8").splitlines()]
    assert len(lines) == 2
    assert {line["status"] for line in lines} == {"completed"}


def test_bot_gate_pauses_and_grows_the_pause() -> None:
    from noxflow.bootstrap.ai_cli import _BotGate

    gate = _BotGate()
    gate.trip()
    first = gate._until
    gate.trip()  # already paused: no change
    assert gate._until == first
    gate._until = 0.0
    gate.trip()
    # 60 -> pause used 60, next 120; second effective trip uses 120, next 240
    assert gate._pause == _BotGate._FIRST_PAUSE * 4


def test_bot_block_detected_from_technical_detail_and_not_from_unavailable() -> None:
    from noxflow.bootstrap.ai_cli import _is_bot_block, _is_unavailable

    blocked = {
        "status": "error",
        "message": "O yt-dlp não conseguiu analisar este vídeo.",
        "technical_detail": "ERROR: [youtube] x: Sign in to confirm you\u2019re not a bot.",
    }
    gone = {"status": "error", "message": "O vídeo não existe, foi removido ou está indisponível."}
    assert _is_bot_block(blocked)
    assert not _is_bot_block(gone)
    assert _is_unavailable(gone)
    assert not _is_unavailable(blocked)

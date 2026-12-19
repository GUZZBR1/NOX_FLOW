from __future__ import annotations

import subprocess
from typing import Any

import pytest

import noxflow.adapters.media.ytdlp_music_search as search_module
from noxflow.adapters.media.ytdlp_music_search import (
    YtDlpMusicSearch,
    parse_search_payload,
)
from noxflow.domain.music import MusicSearchError, MusicSearchErrorCode


class FakeProcess:
    def __init__(
        self,
        *,
        stdout: bytes = b"",
        stderr: bytes = b"",
        returncode: int = 0,
        times_out: bool = False,
    ) -> None:
        self._stdout = stdout
        self._stderr = stderr
        self._times_out = times_out
        # poll() reports an exited process, so the owned-tree signal path is skipped entirely.
        self.returncode = returncode
        self.pid = 0

    def communicate(self, timeout: float | None = None) -> tuple[bytes, bytes]:
        if self._times_out:
            raise subprocess.TimeoutExpired("yt-dlp", timeout or 0.0)
        return self._stdout, self._stderr

    def poll(self) -> int:
        return self.returncode


def _payload(*entries: object) -> dict[str, Any]:
    return {"_type": "playlist", "entries": list(entries)}


def _entry(video_id: str, title: str, **extra: Any) -> dict[str, Any]:
    return {"id": video_id, "title": title, "_type": "url", **extra}


def _search_with(monkeypatch: pytest.MonkeyPatch, process: FakeProcess) -> YtDlpMusicSearch:
    monkeypatch.setattr(search_module, "spawn_owned_process", lambda args: process)
    return YtDlpMusicSearch()


def test_parse_keeps_youtube_order_and_skips_malformed_or_duplicate_entries() -> None:
    candidates = parse_search_payload(
        _payload(
            _entry("AAAAAAAAAAA", "Primeira", channel="Canal A", duration=200),
            "lixo",
            _entry("bad", "ID curto demais", duration=100),
            _entry("BBBBBBBBBBB", "   "),
            _entry("AAAAAAAAAAA", "Duplicada", duration=200),
            _entry("CCCCCCCCCCC", "Terceira", uploader="Canal C", duration=-5),
            _entry("DDDDDDDDDDD", "Quarta", duration="180"),
        ),
        limit=10,
    )
    assert [candidate.video_id for candidate in candidates] == [
        "AAAAAAAAAAA",
        "CCCCCCCCCCC",
        "DDDDDDDDDDD",
    ]
    assert candidates[0].channel == "Canal A"
    assert candidates[1].channel == "Canal C"
    assert candidates[1].duration_seconds is None
    assert candidates[2].duration_seconds is None
    assert [candidate.position for candidate in candidates] == [0, 5, 6]


def test_parse_honours_limit_and_strips_control_characters_from_titles() -> None:
    candidates = parse_search_payload(
        _payload(
            _entry("AAAAAAAAAAA", "Tema\x07\x00 com\nquebra"),
            _entry("BBBBBBBBBBB", "Outro"),
            _entry("CCCCCCCCCCC", "Mais um"),
        ),
        limit=2,
    )
    assert [candidate.video_id for candidate in candidates] == ["AAAAAAAAAAA", "BBBBBBBBBBB"]
    assert candidates[0].title == "Tema com quebra"


@pytest.mark.parametrize("payload", [[], {"entries": None}, {"no": "entries"}])
def test_parse_rejects_payload_without_entry_list(payload: object) -> None:
    with pytest.raises(MusicSearchError) as raised:
        parse_search_payload(payload, limit=5)
    assert raised.value.code is MusicSearchErrorCode.INVALID_RESPONSE


def test_search_runs_ytsearch_selector_without_media_download(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: dict[str, list[str]] = {}

    def spawn(args: list[str]) -> FakeProcess:
        captured["args"] = list(args)
        return FakeProcess(
            stdout=b'{"entries": [{"id": "AAAAAAAAAAA", "title": "Tema", "duration": 200}]}',
        )

    monkeypatch.setattr(search_module, "spawn_owned_process", spawn)
    results = YtDlpMusicSearch().search("Queen  Bohemian", limit=3)

    args = captured["args"]
    assert args[-1] == "ytsearch3:Queen Bohemian"
    assert "--flat-playlist" in args
    assert "--skip-download" in args
    assert "--dump-single-json" in args
    assert "--ignore-config" in args
    assert [candidate.video_id for candidate in results] == ["AAAAAAAAAAA"]


def test_search_maps_network_failure_without_exposing_raw_detail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    search = _search_with(
        monkeypatch,
        FakeProcess(
            returncode=1,
            stderr=b"ERROR: Unable to download webpage: <urlopen error timed out>",
        ),
    )
    with pytest.raises(MusicSearchError) as raised:
        search.search("qualquer coisa", limit=2)
    assert raised.value.code is MusicSearchErrorCode.NETWORK
    assert raised.value.technical_detail is not None


def test_search_reports_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    search = _search_with(monkeypatch, FakeProcess(times_out=True))
    with pytest.raises(MusicSearchError) as raised:
        search.search("demora", limit=2)
    assert raised.value.code is MusicSearchErrorCode.TIMEOUT


def test_search_reports_missing_yt_dlp(monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(args: list[str]) -> FakeProcess:
        raise FileNotFoundError("yt-dlp")

    monkeypatch.setattr(search_module, "spawn_owned_process", missing)
    with pytest.raises(MusicSearchError) as raised:
        YtDlpMusicSearch().search("tema", limit=1)
    assert raised.value.code is MusicSearchErrorCode.TOOL_MISSING


@pytest.mark.parametrize(
    "stdout",
    [b"nao e json", b'{"entries": [], "x": NaN}'],
)
def test_search_rejects_invalid_or_non_standard_json(
    monkeypatch: pytest.MonkeyPatch,
    stdout: bytes,
) -> None:
    search = _search_with(monkeypatch, FakeProcess(stdout=stdout))
    with pytest.raises(MusicSearchError) as raised:
        search.search("tema", limit=1)
    assert raised.value.code is MusicSearchErrorCode.INVALID_RESPONSE


def test_search_rejects_oversized_output(monkeypatch: pytest.MonkeyPatch) -> None:
    search = _search_with(monkeypatch, FakeProcess(stdout=b"x" * (4 * 1024 * 1024 + 1)))
    with pytest.raises(MusicSearchError) as raised:
        search.search("tema", limit=1)
    assert raised.value.code is MusicSearchErrorCode.OUTPUT_LIMIT


@pytest.mark.parametrize("limit", [0, 26, True])
def test_search_validates_limit_before_spawning(
    monkeypatch: pytest.MonkeyPatch,
    limit: Any,
) -> None:
    def must_not_run(args: list[str]) -> FakeProcess:
        raise AssertionError("yt-dlp não deve ser iniciado com limite inválido")

    monkeypatch.setattr(search_module, "spawn_owned_process", must_not_run)
    with pytest.raises(ValueError):
        YtDlpMusicSearch().search("tema", limit=limit)

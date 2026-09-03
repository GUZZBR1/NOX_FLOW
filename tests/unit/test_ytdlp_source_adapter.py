from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from datetime import date
from io import BytesIO
from typing import Any, cast

import pytest

from noxflow.adapters.media import ytdlp_source
from noxflow.adapters.media.ytdlp_source import YtDlpSourceAnalyzer
from noxflow.domain.source import (
    LocalItemState,
    SourceAnalysisError,
    SourceAnalysisErrorCode,
    SourceItem,
    SourceKind,
    SourceRef,
)
from noxflow.domain.video import Availability

PLAYLIST = SourceRef(
    kind=SourceKind.PLAYLIST,
    external_id="PLtest123",
    canonical_url="https://www.youtube.com/playlist?list=PLtest123",
)

CHANNEL = SourceRef(
    kind=SourceKind.CHANNEL,
    external_id="UCabcdefghijklmnopqrstuv",
    canonical_url="https://www.youtube.com/channel/UCabcdefghijklmnopqrstuv",
)


class FakeProcess:
    def __init__(
        self,
        out: bytes = b"",
        err: bytes = b"",
        code: int | None = 0,
    ) -> None:
        self._out = out
        self._err = err
        self.returncode = code
        self.stdout = BytesIO(out)
        self.stderr = BytesIO(err)

    def wait(self, timeout: float | None = None) -> int:
        return self.returncode if self.returncode is not None else 0

    def poll(self) -> int | None:
        return self.returncode

    def kill(self) -> None:
        self.returncode = -9


def _patch_popen(monkeypatch: pytest.MonkeyPatch, process: FakeProcess) -> dict[str, Any]:
    seen: dict[str, Any] = {}

    def factory(*args: object, **kwargs: object) -> FakeProcess:
        seen["args"] = args
        seen["kwargs"] = kwargs
        return process

    monkeypatch.setattr(subprocess, "Popen", factory)
    return seen


def test_safe_args_include_flat_playlist_and_hardening(monkeypatch: pytest.MonkeyPatch) -> None:
    line = (
        json.dumps(
            {
                "id": "abcdefghijk",
                "title": "T",
                "duration": 30,
                "channel_id": "UCabc",
                "upload_date": "20260811",
                "availability": "public",
            }
        ).encode()
        + b"\n"
    )
    seen = _patch_popen(monkeypatch, FakeProcess(out=line))

    items: list[SourceItem] = []
    YtDlpSourceAnalyzer().analyze(
        PLAYLIST,
        on_item=items.append,
        is_cancelled=lambda: False,
    )

    args = seen["args"][0]
    assert args[0] == sys.executable
    assert "--flat-playlist" in args
    assert "--dump-json" in args
    assert "--skip-download" in args
    assert "--no-playlist" not in args  # we WANT playlist support
    assert "--quiet" in args
    assert seen["kwargs"]["shell"] is False
    assert seen["kwargs"]["start_new_session"] is (os.name == "posix")
    assert seen["kwargs"]["creationflags"] == (0x00000200 if os.name == "nt" else 0)
    assert seen["kwargs"]["env"]["PYTHONUTF8"] == "1"
    assert seen["kwargs"]["env"]["PYTHONIOENCODING"] == "utf-8"
    assert PLAYLIST.canonical_url in args
    assert len(items) == 1
    assert items[0].video_id == "abcdefghijk"
    assert items[0].title == "T"
    assert items[0].duration_seconds == 30.0
    assert items[0].upload_date == date(2026, 8, 11)
    assert items[0].position == 1
    assert items[0].local_state is LocalItemState.ANALYZED


def test_empty_playlist_raises_no_results(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_popen(monkeypatch, FakeProcess(out=b"", code=0))
    with pytest.raises(SourceAnalysisError) as captured:
        YtDlpSourceAnalyzer().analyze(PLAYLIST, on_item=lambda _i: None, is_cancelled=lambda: False)
    assert captured.value.code is SourceAnalysisErrorCode.NO_RESULTS


def test_empty_channel_raises_no_results(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_popen(monkeypatch, FakeProcess(out=b"", code=0))
    with pytest.raises(SourceAnalysisError) as captured:
        YtDlpSourceAnalyzer().analyze(CHANNEL, on_item=lambda _i: None, is_cancelled=lambda: False)
    assert captured.value.code is SourceAnalysisErrorCode.NO_RESULTS


def test_many_items_are_emitted_one_by_one(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = (
        "\n".join(
            json.dumps({"id": f"id{i:011d}"[-11:].replace(" ", "a"), "title": f"T{i}"})
            for i in range(50)
        ).encode()
        + b"\n"
    )
    _patch_popen(monkeypatch, FakeProcess(out=payload))

    seen: list[SourceItem] = []
    YtDlpSourceAnalyzer().analyze(PLAYLIST, on_item=seen.append, is_cancelled=lambda: False)
    assert len(seen) == 50
    assert [it.position for it in seen] == list(range(1, 51))


def test_cancellation_short_circuits(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = (
        "\n".join(
            json.dumps({"id": f"id{i:011d}"[-11:].replace(" ", "a"), "title": f"T{i}"})
            for i in range(20)
        ).encode()
        + b"\n"
    )
    _patch_popen(monkeypatch, FakeProcess(out=payload))

    seen: list[SourceItem] = []

    def cancelled() -> bool:
        return len(seen) >= 3

    with pytest.raises(SourceAnalysisError) as captured:
        YtDlpSourceAnalyzer().analyze(PLAYLIST, on_item=seen.append, is_cancelled=cancelled)
    assert captured.value.code is SourceAnalysisErrorCode.CANCELLED
    assert len(seen) == 3


def test_invalid_json_line_raises_invalid_response(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_popen(monkeypatch, FakeProcess(out=b"not-json\n"))
    with pytest.raises(SourceAnalysisError) as captured:
        YtDlpSourceAnalyzer().analyze(PLAYLIST, on_item=lambda _i: None, is_cancelled=lambda: False)
    assert captured.value.code is SourceAnalysisErrorCode.INVALID_RESPONSE


def test_non_finite_json_constants_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = b'{"id":"aaaaaaaaaaa","title":"T","duration":Infinity}\n'
    _patch_popen(monkeypatch, FakeProcess(out=payload))
    with pytest.raises(SourceAnalysisError) as captured:
        YtDlpSourceAnalyzer().analyze(PLAYLIST, on_item=lambda _i: None, is_cancelled=lambda: False)
    assert captured.value.code is SourceAnalysisErrorCode.INVALID_RESPONSE


def test_stderr_classification_for_private_playlist(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_popen(
        monkeypatch,
        FakeProcess(out=b"", err=b"ERROR: Private playlist password=secret", code=1),
    )
    with pytest.raises(SourceAnalysisError) as captured:
        YtDlpSourceAnalyzer().analyze(PLAYLIST, on_item=lambda _i: None, is_cancelled=lambda: False)
    assert captured.value.code is SourceAnalysisErrorCode.PRIVATE
    assert "secret" not in (captured.value.technical_detail or "")


def test_stderr_classification_for_network(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_popen(
        monkeypatch,
        FakeProcess(out=b"", err=b"Temporary failure in name resolution", code=1),
    )
    with pytest.raises(SourceAnalysisError) as captured:
        YtDlpSourceAnalyzer().analyze(PLAYLIST, on_item=lambda _i: None, is_cancelled=lambda: False)
    assert captured.value.code is SourceAnalysisErrorCode.NETWORK


def test_stderr_classification_for_not_found(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_popen(
        monkeypatch,
        FakeProcess(out=b"", err=b"ERROR: playlist does not exist", code=1),
    )
    with pytest.raises(SourceAnalysisError) as captured:
        YtDlpSourceAnalyzer().analyze(PLAYLIST, on_item=lambda _i: None, is_cancelled=lambda: False)
    assert captured.value.code is SourceAnalysisErrorCode.NOT_FOUND


def test_stderr_classification_for_tool_missing(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_popen(
        monkeypatch,
        FakeProcess(out=b"", err=b"No module named yt_dlp", code=1),
    )
    with pytest.raises(SourceAnalysisError) as captured:
        YtDlpSourceAnalyzer().analyze(PLAYLIST, on_item=lambda _i: None, is_cancelled=lambda: False)
    assert captured.value.code is SourceAnalysisErrorCode.TOOL_MISSING


def test_process_start_os_error_is_typed_and_sanitized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*args: object, **kwargs: object) -> FakeProcess:
        raise OSError("/home/person/private token=secret")

    monkeypatch.setattr(subprocess, "Popen", fail)
    with pytest.raises(SourceAnalysisError) as captured:
        YtDlpSourceAnalyzer().analyze(PLAYLIST, on_item=lambda _i: None, is_cancelled=lambda: False)
    assert captured.value.code is SourceAnalysisErrorCode.PROCESS_FAILED
    assert captured.value.technical_detail == "[diretório pessoal]/private token=[REDACTED]"


def test_missing_python_executable_is_tool_missing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*args: object, **kwargs: object) -> FakeProcess:
        raise FileNotFoundError("python")

    monkeypatch.setattr(subprocess, "Popen", fail)
    with pytest.raises(SourceAnalysisError) as captured:
        YtDlpSourceAnalyzer().analyze(PLAYLIST, on_item=lambda _i: None, is_cancelled=lambda: False)
    assert captured.value.code is SourceAnalysisErrorCode.TOOL_MISSING


def test_cancel_is_idempotent_and_kills_only_active_process() -> None:
    process = FakeProcess(code=None)
    analyzer = YtDlpSourceAnalyzer()
    analyzer._process = cast(Any, process)
    analyzer.cancel()
    analyzer.cancel()
    assert process.returncode == -9

    process.returncode = 0
    analyzer.cancel()
    assert process.returncode == 0


def test_prepare_rejects_concurrent_analyzer() -> None:
    analyzer = YtDlpSourceAnalyzer()
    analyzer._process = cast(Any, FakeProcess(code=None))
    with pytest.raises(SourceAnalysisError):
        analyzer.prepare()


def test_no_ytdlp_threads_left_behind(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = b'{"id":"aaaaaaaaaaa","title":"T"}\n'
    _patch_popen(monkeypatch, FakeProcess(out=payload))
    YtDlpSourceAnalyzer().analyze(PLAYLIST, on_item=lambda _i: None, is_cancelled=lambda: False)
    # Allow background drain thread to exit
    import time

    time.sleep(0.1)
    leftovers = [
        thread
        for thread in threading.enumerate()
        if thread.name.startswith("noxflow-ytdlp-source-")
    ]
    assert leftovers == []


def test_oversized_line_triggers_output_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    # A single line larger than the per-line cap
    big_line = b'{"id":"aaaaaaaaaaa","title":"' + b"x" * 70_000 + b'"}\n'
    _patch_popen(monkeypatch, FakeProcess(out=big_line))
    with pytest.raises(SourceAnalysisError) as captured:
        YtDlpSourceAnalyzer().analyze(PLAYLIST, on_item=lambda _i: None, is_cancelled=lambda: False)
    assert captured.value.code is SourceAnalysisErrorCode.OUTPUT_LIMIT


def test_cumulative_stdout_triggers_output_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ytdlp_source, "_MAX_STDOUT", 80)
    payload = (
        b'{"id":"aaaaaaaaaaa","title":"Primeiro item"}\n'
        b'{"id":"bbbbbbbbbbb","title":"Segundo item"}\n'
    )
    _patch_popen(monkeypatch, FakeProcess(out=payload))

    with pytest.raises(SourceAnalysisError) as captured:
        YtDlpSourceAnalyzer().analyze(
            PLAYLIST,
            on_item=lambda _item: None,
            is_cancelled=lambda: False,
        )

    assert captured.value.code is SourceAnalysisErrorCode.OUTPUT_LIMIT


def test_item_skipped_when_id_invalid(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = (
        json.dumps({"id": "bad", "title": "T"}).encode()
        + b"\n"
        + json.dumps({"id": "aaaaaaaaaaa", "title": "OK"}).encode()
        + b"\n"
    )
    _patch_popen(monkeypatch, FakeProcess(out=payload))
    seen: list[SourceItem] = []
    YtDlpSourceAnalyzer().analyze(PLAYLIST, on_item=seen.append, is_cancelled=lambda: False)
    assert len(seen) == 1
    assert seen[0].title == "OK"


def test_item_external_text_fields_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = (
        json.dumps(
            {
                "id": "aaaaaaaaaaa",
                "title": "T" * 600,
                "channel_id": "X" * 300,
                "url": "https://example.invalid/" + "x" * 3000,
            }
        ).encode()
        + b"\n"
    )
    _patch_popen(monkeypatch, FakeProcess(out=payload))
    seen: list[SourceItem] = []
    YtDlpSourceAnalyzer().analyze(PLAYLIST, on_item=seen.append, is_cancelled=lambda: False)
    assert len(seen) == 1
    assert len(seen[0].title) == 500
    assert seen[0].channel_external_id is not None
    assert len(seen[0].channel_external_id) == 200
    assert seen[0].url is not None
    assert len(seen[0].url) == 2048


def test_availability_maps(monkeypatch: pytest.MonkeyPatch) -> None:
    from noxflow.domain.video import Availability

    for raw, expected in [
        ("public", Availability.PUBLIC),
        ("private", Availability.PRIVATE),
        ("unavailable", Availability.UNAVAILABLE),
        ("unlisted", Availability.UNLISTED),
        ("premium_only", Availability.PREMIUM_ONLY),
        ("subscriber_only", Availability.SUBSCRIBER_ONLY),
        ("needs_auth", Availability.NEEDS_AUTH),
        ("other", Availability.UNKNOWN),
    ]:
        payload = (
            json.dumps({"id": "aaaaaaaaaaa", "title": "T", "availability": raw}).encode() + b"\n"
        )
        _patch_popen(monkeypatch, FakeProcess(out=payload))
        seen: list[SourceItem] = []
        YtDlpSourceAnalyzer().analyze(PLAYLIST, on_item=seen.append, is_cancelled=lambda: False)
        assert seen[0].availability is expected, f"failed for {raw}"


def test_unavailable_item_without_title_uses_safe_placeholder(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = b'{"id":"aaaaaaaaaaa","availability":"unavailable"}\n'
    _patch_popen(monkeypatch, FakeProcess(out=payload))
    seen: list[SourceItem] = []

    YtDlpSourceAnalyzer().analyze(PLAYLIST, on_item=seen.append, is_cancelled=lambda: False)

    assert seen[0].title == "Vídeo indisponível"
    assert seen[0].availability is Availability.UNAVAILABLE


def test_position_is_assigned_in_order(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = (
        json.dumps({"id": "aaaaaaaaaaa", "title": "A"}).encode()
        + b"\n"
        + json.dumps({"id": "bbbbbbbbbbb", "title": "B"}).encode()
        + b"\n"
        + json.dumps({"id": "ccccccccccc", "title": "C"}).encode()
        + b"\n"
    )
    _patch_popen(monkeypatch, FakeProcess(out=payload))
    seen: list[SourceItem] = []
    YtDlpSourceAnalyzer().analyze(PLAYLIST, on_item=seen.append, is_cancelled=lambda: False)
    assert [it.video_id for it in seen] == ["aaaaaaaaaaa", "bbbbbbbbbbb", "ccccccccccc"]
    assert [it.position for it in seen] == [1, 2, 3]

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
from io import BytesIO
from pathlib import Path
from typing import Any, cast

import pytest

from noxflow.adapters.media import ytdlp_transcript
from noxflow.adapters.media.ytdlp_transcript import YtDlpTranscriptSource
from noxflow.domain.transcript import (
    SubtitleTrack,
    TrackType,
    TranscriptError,
    TranscriptErrorCode,
)

VIDEO_ID = "dQw4w9WgXcQ"


class FakeProcess:
    def __init__(self, out: bytes = b"", err: bytes = b"", code: int | None = 0) -> None:
        self.returncode = code
        self.stdout = BytesIO(out)
        self.stderr = BytesIO(err)
        self.pid = 24680

    def wait(self, timeout: float | None = None) -> int:
        del timeout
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


def _track(kind: TrackType = TrackType.MANUAL, source_format: str = "vtt") -> SubtitleTrack:
    return SubtitleTrack(
        VIDEO_ID,
        "pt-BR",
        "Português (Brasil)",
        kind,
        source_format,
        f"https://www.youtube.com/watch?v={VIDEO_ID}",
    )


def test_discovery_uses_hardened_subtitle_only_process_and_maps_tracks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = {
        "id": VIDEO_ID,
        "subtitles": {
            "pt-BR": [
                {"ext": "srt", "name": "Português", "url": "https://srt"},
                {"ext": "vtt", "name": "Português (Brasil)", "url": "https://vtt"},
            ],
            "live_chat": [{"ext": "vtt", "url": "https://chat"}],
        },
        "automatic_captions": {
            "pt-BR": [{"ext": "vtt", "name": "Português", "url": "https://auto"}],
            "ja": [{"ext": "json3", "name": "日本語", "url": "https://json"}],
        },
    }
    seen = _patch_popen(monkeypatch, FakeProcess(json.dumps(payload).encode("utf-8")))

    tracks = YtDlpTranscriptSource().discover(VIDEO_ID)

    args = seen["args"][0]
    assert args == [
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
        "--dump-single-json",
        f"https://www.youtube.com/watch?v={VIDEO_ID}",
    ]
    assert seen["kwargs"]["shell"] is False
    assert seen["kwargs"]["start_new_session"] is (os.name == "posix")
    assert seen["kwargs"]["creationflags"] == (0x00000200 if os.name == "nt" else 0)
    assert seen["kwargs"]["env"]["PYTHONUTF8"] == "1"
    assert seen["kwargs"]["env"]["PYTHONIOENCODING"] == "utf-8"
    assert [(track.language_code, track.track_type, track.source_format) for track in tracks] == [
        ("pt-BR", TrackType.MANUAL, "vtt"),
        ("pt-BR", TrackType.AUTOMATIC, "vtt"),
    ]


@pytest.mark.parametrize(
    "payload",
    [b"not-json", b"[]", b'{"id":"other-video"}', b'{"id":"dQw4w9WgXcQ","x":NaN}'],
)
def test_discovery_rejects_malformed_or_mismatched_payload(
    monkeypatch: pytest.MonkeyPatch, payload: bytes
) -> None:
    _patch_popen(monkeypatch, FakeProcess(payload))

    with pytest.raises(TranscriptError) as captured:
        YtDlpTranscriptSource().discover(VIDEO_ID)

    assert captured.value.code is TranscriptErrorCode.SOURCE_INVALID


def test_discovery_rejects_unsafe_video_id_before_starting_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def factory(*args: object, **kwargs: object) -> FakeProcess:
        nonlocal calls
        calls += 1
        return FakeProcess()

    monkeypatch.setattr(subprocess, "Popen", factory)

    with pytest.raises(TranscriptError) as captured:
        YtDlpTranscriptSource().discover("../../unsafe")

    assert captured.value.code is TranscriptErrorCode.SOURCE_INVALID
    assert calls == 0


@pytest.mark.parametrize(
    ("kind", "flag"),
    [
        (TrackType.MANUAL, "--write-subs"),
        (TrackType.AUTOMATIC, "--write-auto-subs"),
    ],
)
def test_obtain_materializes_only_exact_subtitle_in_controlled_temporary_directory(
    monkeypatch: pytest.MonkeyPatch,
    kind: TrackType,
    flag: str,
) -> None:
    seen: dict[str, object] = {}

    def factory(args: list[str], **kwargs: object) -> FakeProcess:
        seen["args"] = args
        seen["kwargs"] = kwargs
        paths_value = args[args.index("--paths") + 1]
        root = Path(paths_value.removeprefix("home:"))
        seen["root"] = root
        (root / f"{VIDEO_ID}.pt-BR.vtt").write_text(
            "WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nOlá, 世界 👋\n",
            encoding="utf-8",
        )
        return FakeProcess()

    monkeypatch.setattr(subprocess, "Popen", factory)

    source = YtDlpTranscriptSource().obtain(_track(kind), is_cancelled=lambda: False)

    args = cast(list[str], seen["args"])
    assert flag in args
    assert "--skip-download" in args
    assert "--sub-langs" in args and args[args.index("--sub-langs") + 1] == "pt-BR"
    assert "--sub-format" in args and args[args.index("--sub-format") + 1] == "vtt"
    assert args[args.index("--output") + 1] == "%(id)s.%(ext)s"
    kwargs = cast(dict[str, object], seen["kwargs"])
    assert kwargs["shell"] is False
    assert kwargs["stdout"] == subprocess.PIPE
    assert kwargs["stderr"] == subprocess.PIPE
    assert kwargs["text"] is False
    assert kwargs["start_new_session"] is (os.name == "posix")
    assert kwargs["creationflags"] == (0x00000200 if os.name == "nt" else 0)
    environment = cast(dict[str, str], kwargs["env"])
    assert environment["PYTHONUTF8"] == "1"
    assert environment["PYTHONIOENCODING"] == "utf-8"
    assert source.source_format == "vtt"
    assert "Olá, 世界 👋" in source.content
    assert not cast(Path, seen["root"]).exists()


def test_obtain_accepts_utf8_bom_but_returns_text_without_bom(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def factory(args: list[str], **kwargs: object) -> FakeProcess:
        del kwargs
        root = Path(args[args.index("--paths") + 1].removeprefix("home:"))
        (root / f"{VIDEO_ID}.pt-BR.vtt").write_bytes(b"\xef\xbb\xbfWEBVTT\n")
        return FakeProcess()

    monkeypatch.setattr(subprocess, "Popen", factory)

    source = YtDlpTranscriptSource().obtain(_track(), is_cancelled=lambda: False)

    assert source.content == "WEBVTT\n"


def test_obtain_rejects_unsupported_source_format_before_process(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def factory(*args: object, **kwargs: object) -> FakeProcess:
        nonlocal calls
        calls += 1
        return FakeProcess()

    monkeypatch.setattr(subprocess, "Popen", factory)

    with pytest.raises(TranscriptError) as captured:
        YtDlpTranscriptSource().obtain(_track(source_format="json3"), is_cancelled=lambda: False)

    assert captured.value.code is TranscriptErrorCode.SOURCE_INVALID
    assert calls == 0


def test_obtain_honors_pre_cancel_without_process_or_temporary_artifact(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    def factory(*args: object, **kwargs: object) -> FakeProcess:
        nonlocal calls
        calls += 1
        return FakeProcess()

    monkeypatch.setattr(subprocess, "Popen", factory)

    with pytest.raises(TranscriptError) as captured:
        YtDlpTranscriptSource().obtain(_track(), is_cancelled=lambda: True)

    assert captured.value.code is TranscriptErrorCode.CANCELLED
    assert calls == 0


def test_missing_exact_downloaded_track_is_typed_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_popen(monkeypatch, FakeProcess())

    with pytest.raises(TranscriptError) as captured:
        YtDlpTranscriptSource().obtain(_track(), is_cancelled=lambda: False)

    assert captured.value.code is TranscriptErrorCode.TRACK_UNAVAILABLE


def test_source_size_limit_is_enforced_before_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def factory(args: list[str], **kwargs: object) -> FakeProcess:
        del kwargs
        root = Path(args[args.index("--paths") + 1].removeprefix("home:"))
        path = root / f"{VIDEO_ID}.pt-BR.vtt"
        path.write_bytes(b"x" * (ytdlp_transcript.MAX_SOURCE_BYTES + 1))
        return FakeProcess()

    monkeypatch.setattr(subprocess, "Popen", factory)

    with pytest.raises(TranscriptError) as captured:
        YtDlpTranscriptSource().obtain(_track(), is_cancelled=lambda: False)

    assert captured.value.code is TranscriptErrorCode.SOURCE_TOO_LARGE


@pytest.mark.parametrize(
    ("stderr", "expected"),
    [
        (b"No module named yt_dlp", TranscriptErrorCode.TOOL_MISSING),
        (
            b"Unsupported Python version; newer version required",
            TranscriptErrorCode.TOOL_INCOMPATIBLE,
        ),
        (b"requested format is not available", TranscriptErrorCode.TRACK_UNAVAILABLE),
        (b"Temporary failure in name resolution token=secret", TranscriptErrorCode.NETWORK_ERROR),
        (b"external failure password=secret", TranscriptErrorCode.SOURCE_DOWNLOAD_FAILED),
    ],
)
def test_process_failure_is_classified_and_sanitized(
    monkeypatch: pytest.MonkeyPatch,
    stderr: bytes,
    expected: TranscriptErrorCode,
) -> None:
    _patch_popen(monkeypatch, FakeProcess(err=stderr, code=1))

    with pytest.raises(TranscriptError) as captured:
        YtDlpTranscriptSource().discover(VIDEO_ID)

    assert captured.value.code is expected
    assert "secret" not in (captured.value.technical_detail or "")


def test_timeout_terminates_process_and_leaves_no_current_handle(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class RunningProcess(FakeProcess):
        def wait(self, timeout: float | None = None) -> int:
            raise subprocess.TimeoutExpired("yt_dlp", timeout or 0)

    process = RunningProcess(code=None)
    _patch_popen(monkeypatch, process)
    terminated: list[FakeProcess] = []

    def terminate(active: FakeProcess) -> None:
        terminated.append(active)
        active.returncode = -9

    monkeypatch.setattr(ytdlp_transcript, "_terminate_process", terminate)
    adapter = YtDlpTranscriptSource(timeout_seconds=0.001)

    with pytest.raises(TranscriptError) as captured:
        adapter.discover(VIDEO_ID)

    assert captured.value.code is TranscriptErrorCode.TIMEOUT
    assert terminated == [process]
    assert adapter._process is None


@pytest.mark.skipif(sys.platform == "win32", reason="SIGKILL não existe no Windows")
def test_termination_escalates_sigterm_to_sigkill(monkeypatch: pytest.MonkeyPatch) -> None:
    sigkill = signal.Signals(getattr(signal, "SIGKILL", 9))

    class StubbornProcess(FakeProcess):
        def wait(self, timeout: float | None = None) -> int:
            raise subprocess.TimeoutExpired("yt_dlp", timeout or 0)

    process = StubbornProcess(code=None)
    signals: list[signal.Signals] = []

    def record(active: FakeProcess, sent: signal.Signals) -> None:
        assert active is process
        signals.append(sent)
        if sent is sigkill:
            active.returncode = -9

    monkeypatch.setattr(ytdlp_transcript, "_signal_process_tree", record)

    ytdlp_transcript._terminate_process(cast(Any, process))

    assert signals == [signal.SIGTERM, sigkill]


def test_prepare_rejects_concurrent_process_and_cancel_is_idempotent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class InertTimer:
        def __init__(self, *_args: object, **_kwargs: object) -> None:
            self.name = ""
            self.daemon = False

        def start(self) -> None:
            pass

    process = FakeProcess(code=None)
    adapter = YtDlpTranscriptSource()
    adapter._process = cast(Any, process)
    signals: list[signal.Signals] = []

    def record(active: FakeProcess, sent: signal.Signals) -> None:
        if active.poll() is not None:
            return
        signals.append(sent)
        active.returncode = -15

    monkeypatch.setattr(ytdlp_transcript, "_signal_process_tree", record)
    monkeypatch.setattr(threading, "Timer", InertTimer)

    with pytest.raises(TranscriptError) as captured:
        adapter.prepare()
    adapter.cancel()
    adapter.cancel()

    assert captured.value.code is TranscriptErrorCode.INTERNAL
    assert signals == [signal.SIGTERM]

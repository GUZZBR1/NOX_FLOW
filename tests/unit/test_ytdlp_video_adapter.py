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

from noxflow.adapters.media.ytdlp_video import YtDlpVideoAnalyzer
from noxflow.domain.video import (
    Availability,
    LiveStatus,
    VideoAnalysisError,
    VideoAnalysisErrorCode,
    VideoUrl,
)

URL = VideoUrl("abcdefghijk")


class FakeProcess:
    def __init__(self, out: bytes = b"{}", err: bytes = b"", code: int | None = 0) -> None:
        self.out = out
        self.err = err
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


def test_exact_safe_args_and_complete_mapping(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {
        "id": URL.video_id,
        "title": "Título",
        "channel": "Canal",
        "channel_id": "UC123",
        "duration": 12.5,
        "upload_date": "20260811",
        "description": "Descrição",
        "view_count": 42,
        "availability": "public",
        "live_status": "was_live",
        "webpage_url": URL.normalized,
        "thumbnail": "https://i.ytimg.com/example.jpg",
    }
    seen = _patch_popen(monkeypatch, FakeProcess(json.dumps(payload).encode()))

    result = YtDlpVideoAnalyzer().extract(URL)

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
        "--dump-single-json",
        "--quiet",
        "--no-warnings",
        URL.normalized,
    ]
    assert seen["kwargs"]["shell"] is False
    assert seen["kwargs"]["start_new_session"] is (os.name == "posix")
    assert seen["kwargs"]["creationflags"] == (0x00000200 if os.name == "nt" else 0)
    assert seen["kwargs"]["env"]["PYTHONUTF8"] == "1"
    assert seen["kwargs"]["env"]["PYTHONIOENCODING"] == "utf-8"
    assert result.title == "Título"
    assert result.channel_id == "UC123"
    assert result.upload_date == date(2026, 8, 11)
    assert result.view_count == 42
    assert result.thumbnail_url == "https://i.ytimg.com/example.jpg"


@pytest.mark.parametrize("payload", [b"x", b"[]", b'{"id":"abcdefghijk"}'])
def test_invalid_response(monkeypatch: pytest.MonkeyPatch, payload: bytes) -> None:
    _patch_popen(monkeypatch, FakeProcess(payload))
    with pytest.raises(VideoAnalysisError) as captured:
        YtDlpVideoAnalyzer().extract(URL)
    assert captured.value.code is VideoAnalysisErrorCode.INVALID_RESPONSE


def test_id_mismatch(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_popen(monkeypatch, FakeProcess(b'{"id":"zzzzzzzzzzz","title":"T"}'))
    with pytest.raises(VideoAnalysisError) as captured:
        YtDlpVideoAnalyzer().extract(URL)
    assert captured.value.code is VideoAnalysisErrorCode.INVALID_RESPONSE


@pytest.mark.parametrize(
    ("stderr", "code"),
    [
        (b"ERROR: Private video password=secret", VideoAnalysisErrorCode.PRIVATE),
        (
            b"Temporary failure in name resolution token=secret",
            VideoAnalysisErrorCode.NETWORK,
        ),
        (b"No module named yt_dlp", VideoAnalysisErrorCode.TOOL_MISSING),
        (b"ERROR: Video unavailable", VideoAnalysisErrorCode.NOT_FOUND),
        (
            b"Unsupported Python version; newer version required",
            VideoAnalysisErrorCode.TOOL_INCOMPATIBLE,
        ),
        (b"This video is not available in your country", VideoAnalysisErrorCode.REGION_BLOCKED),
        (b"Please confirm your age; age restricted", VideoAnalysisErrorCode.RESTRICTED),
        (b"This video is members-only", VideoAnalysisErrorCode.RESTRICTED),
        (b"External failure without classification", VideoAnalysisErrorCode.PROCESS_FAILED),
    ],
)
def test_nonzero_maps_and_sanitizes(
    monkeypatch: pytest.MonkeyPatch, stderr: bytes, code: VideoAnalysisErrorCode
) -> None:
    _patch_popen(monkeypatch, FakeProcess(b"", stderr, 1))
    with pytest.raises(VideoAnalysisError) as captured:
        YtDlpVideoAnalyzer().extract(URL)
    assert captured.value.code is code
    assert "secret" not in (captured.value.technical_detail or "")


def test_stdout_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    _patch_popen(monkeypatch, FakeProcess(b"x" * (8 * 1024 * 1024 + 1)))
    with pytest.raises(VideoAnalysisError) as captured:
        YtDlpVideoAnalyzer().extract(URL)
    assert captured.value.code is VideoAnalysisErrorCode.OUTPUT_LIMIT


def test_timeout_kills_process(monkeypatch: pytest.MonkeyPatch) -> None:
    class Timed(FakeProcess):
        def wait(self, timeout: float | None = None) -> int:
            raise subprocess.TimeoutExpired("yt_dlp", timeout or 0.0)

    process = Timed(code=None)
    _patch_popen(monkeypatch, process)
    with pytest.raises(VideoAnalysisError) as captured:
        YtDlpVideoAnalyzer(timeout_seconds=0.01).extract(URL)
    assert captured.value.code is VideoAnalysisErrorCode.TIMEOUT
    assert process.returncode == -9
    assert not any(thread.name.startswith("noxflow-ytdlp-") for thread in threading.enumerate())


def test_cancel_is_idempotent_and_kills_only_active_process() -> None:
    process = FakeProcess(code=None)
    analyzer = YtDlpVideoAnalyzer()
    analyzer._process = cast(Any, process)
    analyzer.cancel()
    analyzer.cancel()
    assert process.returncode == -9

    process.returncode = 0
    analyzer.cancel()
    assert process.returncode == 0


def test_missing_optional_or_unexpected_types_are_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = {
        "id": URL.video_id,
        "title": "T",
        "duration": True,
        "view_count": "many",
        "upload_date": "invalid",
        "description": 123,
    }
    _patch_popen(monkeypatch, FakeProcess(json.dumps(payload).encode()))
    result = YtDlpVideoAnalyzer().extract(URL)
    assert result.duration_seconds is None
    assert result.view_count is None
    assert result.upload_date is None
    assert result.description is None


def test_external_text_fields_are_bounded(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {
        "id": URL.video_id,
        "title": "T" * 600,
        "description": "D" * 5_000,
        "thumbnail": "https://example.invalid/" + "x" * 3_000,
    }
    _patch_popen(monkeypatch, FakeProcess(json.dumps(payload).encode()))
    result = YtDlpVideoAnalyzer().extract(URL)
    assert len(result.title) == 500
    assert result.description is not None and len(result.description) == 4_000
    assert result.thumbnail_url is not None and len(result.thumbnail_url) == 2_048


def test_process_start_os_error_is_typed_and_sanitized(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*args: object, **kwargs: object) -> FakeProcess:
        raise OSError("/home/person/private token=secret")

    monkeypatch.setattr(subprocess, "Popen", fail)
    with pytest.raises(VideoAnalysisError) as captured:
        YtDlpVideoAnalyzer().extract(URL)
    assert captured.value.code is VideoAnalysisErrorCode.PROCESS_FAILED
    assert captured.value.technical_detail == "[diretório pessoal]/private token=[REDACTED]"


def test_missing_python_executable_is_reported_as_missing_tool(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*args: object, **kwargs: object) -> FakeProcess:
        raise FileNotFoundError("python")

    monkeypatch.setattr(subprocess, "Popen", fail)
    with pytest.raises(VideoAnalysisError) as captured:
        YtDlpVideoAnalyzer().extract(URL)
    assert captured.value.code is VideoAnalysisErrorCode.TOOL_MISSING


@pytest.mark.parametrize(
    ("external", "expected"),
    [("is_live", LiveStatus.IS_LIVE), ("is_upcoming", LiveStatus.UPCOMING)],
)
def test_live_status_mapping(
    monkeypatch: pytest.MonkeyPatch, external: str, expected: LiveStatus
) -> None:
    payload = {"id": URL.video_id, "title": "Live", "live_status": external}
    _patch_popen(monkeypatch, FakeProcess(json.dumps(payload).encode()))
    assert YtDlpVideoAnalyzer().extract(URL).live_status is expected


@pytest.mark.parametrize(
    ("external", "expected"),
    [
        ("unlisted", Availability.UNLISTED),
        ("premium_only", Availability.PREMIUM_ONLY),
        ("subscriber_only", Availability.SUBSCRIBER_ONLY),
        ("needs_auth", Availability.NEEDS_AUTH),
    ],
)
def test_limited_availability_mapping_adds_warning(
    monkeypatch: pytest.MonkeyPatch, external: str, expected: Availability
) -> None:
    payload = {"id": URL.video_id, "title": "Limited", "availability": external}
    _patch_popen(monkeypatch, FakeProcess(json.dumps(payload).encode()))
    result = YtDlpVideoAnalyzer().extract(URL)
    assert result.availability is expected
    assert result.warning


@pytest.mark.parametrize("constant", ["Infinity", "-Infinity", "NaN"])
def test_non_finite_json_numbers_are_rejected(
    monkeypatch: pytest.MonkeyPatch, constant: str
) -> None:
    payload = f'{{"id":"{URL.video_id}","title":"T","duration":{constant}}}'.encode()
    _patch_popen(monkeypatch, FakeProcess(payload))
    with pytest.raises(VideoAnalysisError) as captured:
        YtDlpVideoAnalyzer().extract(URL)
    assert captured.value.code is VideoAnalysisErrorCode.INVALID_RESPONSE


@pytest.mark.parametrize("number", ["1e999", "-1"])
def test_invalid_finite_domain_duration_is_external_response_error(
    monkeypatch: pytest.MonkeyPatch, number: str
) -> None:
    payload = f'{{"id":"{URL.video_id}","title":"T","duration":{number}}}'.encode()
    _patch_popen(monkeypatch, FakeProcess(payload))
    with pytest.raises(VideoAnalysisError) as captured:
        YtDlpVideoAnalyzer().extract(URL)
    assert captured.value.code is VideoAnalysisErrorCode.INVALID_RESPONSE


def test_oversized_integer_duration_is_external_response_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = (f'{{"id":"{URL.video_id}","title":"T","duration":1' + "0" * 400 + "}").encode()
    _patch_popen(monkeypatch, FakeProcess(payload))
    with pytest.raises(VideoAnalysisError) as captured:
        YtDlpVideoAnalyzer().extract(URL)
    assert captured.value.code is VideoAnalysisErrorCode.INVALID_RESPONSE

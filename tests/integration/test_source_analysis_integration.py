from __future__ import annotations

import ctypes
import os
import threading
import time
from pathlib import Path

import pytest

from noxflow.adapters.media.ytdlp_source import YtDlpSourceAnalyzer
from noxflow.application.source_analysis import SourceAnalysis
from noxflow.domain.source import (
    SourceAnalysisError,
    SourceAnalysisErrorCode,
    SourceAnalysisState,
    SourceKind,
    SourceRef,
)

SOURCE = SourceRef(
    kind=SourceKind.PLAYLIST,
    external_id="PLintegration",
    canonical_url="https://www.youtube.com/playlist?list=PLintegration",
)


def test_real_subprocess_streams_source_without_creating_media(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_module = tmp_path / "yt_dlp.py"
    fake_module.write_text(
        "import json\n"
        "for index in range(3):\n"
        "    print(json.dumps({"
        "'id': f'v{index:010d}', "
        "'title': f'Vídeo {index}', "
        "'availability': 'public'"
        "}), flush=True)\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    use_case = SourceAnalysis(YtDlpSourceAnalyzer(timeout_seconds=5))
    use_case.prepare()
    batches: list[tuple[object, ...]] = []

    result = use_case.analyze(SOURCE, on_batch=batches.append)

    assert result.state is SourceAnalysisState.COMPLETED
    assert result.analyzed_count == 3
    assert [item.title for item in result.items] == ["Vídeo 0", "Vídeo 1", "Vídeo 2"]
    assert sum(len(batch) for batch in batches) == 3
    media_suffixes = {".mp4", ".webm", ".mkv", ".mp3", ".m4a", ".vtt", ".jpg"}
    assert not any(path.suffix in media_suffixes for path in tmp_path.rglob("*"))


@pytest.mark.skipif(os.name != "posix", reason="prova específica do grupo de processos Linux")
def test_source_timeout_interrupts_blocking_stdout(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "yt_dlp.py").write_text(
        "import time\ntime.sleep(30)\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    analyzer = YtDlpSourceAnalyzer(timeout_seconds=0.1)
    analyzer.prepare()
    started = time.monotonic()

    with pytest.raises(SourceAnalysisError) as captured:
        analyzer.analyze(SOURCE, on_item=lambda _item: None, is_cancelled=lambda: False)

    assert captured.value.code is SourceAnalysisErrorCode.TIMEOUT
    assert time.monotonic() - started < 2


@pytest.mark.skipif(os.name != "posix", reason="prova específica do grupo de processos Linux")
def test_cancel_escalates_when_process_ignores_sigterm(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "yt_dlp.py").write_text(
        "import os, signal, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "open('source-ready.pid', 'w', encoding='utf-8').write(str(os.getpid()))\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    analyzer = YtDlpSourceAnalyzer(timeout_seconds=10)
    analyzer.prepare()
    errors: list[SourceAnalysisError] = []

    def run() -> None:
        try:
            analyzer.analyze(SOURCE, on_item=lambda _item: None, is_cancelled=lambda: False)
        except SourceAnalysisError as exc:
            errors.append(exc)

    worker = threading.Thread(target=run)
    worker.start()
    deadline = time.monotonic() + 2
    ready = tmp_path / "source-ready.pid"
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    assert ready.exists()

    started = time.monotonic()
    analyzer.cancel()
    worker.join(timeout=2)

    assert not worker.is_alive()
    assert errors[0].code is SourceAnalysisErrorCode.CANCELLED
    assert time.monotonic() - started < 2
    pid = int(ready.read_text(encoding="utf-8"))
    assert not _process_active(pid)


def test_source_cancel_terminates_owned_process_tree(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_module = tmp_path / "yt_dlp.py"
    fake_module.write_text(
        "import json, signal, subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        "open('source-child.pid', 'w', encoding='utf-8').write(str(child.pid))\n"
        "def stop(signum, frame):\n"
        "    child.wait(timeout=2)\n"
        "    raise SystemExit(0)\n"
        "signal.signal(signal.SIGTERM, stop)\n"
        "print(json.dumps({'id': 'aaaaaaaaaaa', 'title': 'Primeiro'}), flush=True)\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    analyzer = YtDlpSourceAnalyzer(timeout_seconds=5)
    analyzer.prepare()

    with pytest.raises(SourceAnalysisError) as captured:
        analyzer.analyze(
            SOURCE,
            on_item=lambda _item: analyzer.cancel(),
            is_cancelled=lambda: False,
        )

    assert captured.value.code is SourceAnalysisErrorCode.CANCELLED

    child_pid = int((tmp_path / "source-child.pid").read_text(encoding="utf-8"))
    deadline = time.monotonic() + 2
    while _process_active(child_pid) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not _process_active(child_pid)


def _process_active(pid: int) -> bool:
    if os.name == "nt":
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.restype = ctypes.c_void_p
        handle = kernel32.OpenProcess(0x1000, False, pid)
        if not handle:
            return False
        exit_code = ctypes.c_ulong()
        try:
            return bool(kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))) and (
                exit_code.value == 259
            )
        finally:
            kernel32.CloseHandle(handle)
    stat = Path(f"/proc/{pid}/stat")
    try:
        return stat.read_text(encoding="utf-8").split()[2] != "Z"
    except FileNotFoundError:
        return False

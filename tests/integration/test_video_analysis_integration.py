from __future__ import annotations

import os
import time
from pathlib import Path

import pytest

from noxflow.adapters.media.ytdlp_video import YtDlpVideoAnalyzer
from noxflow.application.video_analysis import VideoAnalysis
from noxflow.domain.video import VideoAnalysisError, VideoAnalysisErrorCode


def test_real_subprocess_maps_metadata_without_creating_media(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_module = tmp_path / "yt_dlp.py"
    fake_module.write_text(
        "import json\n"
        "print(json.dumps({"
        "'id': 'abcdefghijk', "
        "'title': 'Vídeo sintético', "
        "'channel': 'Canal de teste', "
        "'duration': 65, "
        "'availability': 'public', "
        "'webpage_url': 'https://www.youtube.com/watch?v=abcdefghijk'"
        "}))\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    analyzer = YtDlpVideoAnalyzer(timeout_seconds=5)
    use_case = VideoAnalysis(analyzer)
    use_case.prepare()

    result = use_case.analyze("https://youtu.be/abcdefghijk")

    assert result.title == "Vídeo sintético"
    assert result.duration_formatted == "1:05"
    assert result.webpage_url == "https://www.youtube.com/watch?v=abcdefghijk"
    media_suffixes = {".mp4", ".webm", ".mkv", ".mp3", ".m4a", ".vtt", ".jpg"}
    assert not any(path.suffix in media_suffixes for path in tmp_path.rglob("*"))


@pytest.mark.skipif(os.name != "posix", reason="prova específica do grupo de processos Linux")
def test_timeout_terminates_the_dedicated_process_group(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fake_module = tmp_path / "yt_dlp.py"
    fake_module.write_text(
        "import signal, subprocess, sys, time\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])\n"
        "open('child.pid', 'w', encoding='utf-8').write(str(child.pid))\n"
        "def stop(signum, frame):\n"
        "    child.wait(timeout=2)\n"
        "    raise SystemExit(0)\n"
        "signal.signal(signal.SIGTERM, stop)\n"
        "time.sleep(30)\n",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    analyzer = YtDlpVideoAnalyzer(timeout_seconds=0.2)
    use_case = VideoAnalysis(analyzer)
    use_case.prepare()

    with pytest.raises(VideoAnalysisError) as captured:
        use_case.analyze("https://youtu.be/abcdefghijk")

    assert captured.value.code is VideoAnalysisErrorCode.TIMEOUT
    child_pid = int((tmp_path / "child.pid").read_text(encoding="utf-8"))
    deadline = time.monotonic() + 2
    while _process_active(child_pid) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not _process_active(child_pid)


def _process_active(pid: int) -> bool:
    stat = Path(f"/proc/{pid}/stat")
    try:
        return stat.read_text(encoding="utf-8").split()[2] != "Z"
    except FileNotFoundError:
        return False

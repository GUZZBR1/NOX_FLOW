from __future__ import annotations

import json
from pathlib import Path

import pytest

from noxflow.adapters.media.ytdlp_media import (
    YtDlpMediaDownloader,
    _DownloadProgressAggregator,
    _parse_progress,
)
from noxflow.domain.media import MediaError, MediaErrorCode, VideoOutputPlan, VideoProfile
from noxflow.ports.media_download import DownloadProgress

VIDEO_ID = "abcdefghijk"


def plan(*, audio: str | None = "140") -> VideoOutputPlan:
    return VideoOutputPlan(
        profile=VideoProfile.RESOLUTION,
        target_height=1080,
        video_format_id="137",
        audio_format_id=audio,
        output_container="mp4",
        needs_merge=audio is not None,
        needs_remux=False,
        needs_video_transcode=False,
        estimated_size_bytes=None,
        estimated_size_is_exact=False,
    )


def test_discovery_normalizes_only_useful_fields(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {
        "id": VIDEO_ID,
        "title": "must not cross boundary",
        "formats": [
            {
                "format_id": "137",
                "ext": "mp4",
                "width": 1920,
                "height": 1080,
                "fps": 60,
                "vcodec": "avc1.64002a",
                "acodec": "none",
                "dynamic_range": "SDR",
                "filesize": 1234,
                "tbr": 4500.5,
                "unknown_large_payload": {"secret": "ignored"},
            }
        ],
    }
    downloader = YtDlpMediaDownloader()
    monkeypatch.setattr(downloader, "_run", lambda *args, **kwargs: json.dumps(payload).encode())

    formats = downloader.discover_formats(VIDEO_ID)

    assert formats[0].format_id == "137"
    assert formats[0].fps == 60
    assert not hasattr(formats[0], "unknown_large_payload")


def test_discovery_rejects_live_in_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    downloader = YtDlpMediaDownloader()
    payload = {"id": VIDEO_ID, "is_live": True, "formats": []}
    monkeypatch.setattr(downloader, "_run", lambda *args, **kwargs: json.dumps(payload).encode())

    with pytest.raises(MediaError) as raised:
        downloader.discover_formats(VIDEO_ID)

    assert raised.value.code is MediaErrorCode.FORMAT_UNAVAILABLE


def test_discovery_uses_metadata_only_hardened_arguments(monkeypatch: pytest.MonkeyPatch) -> None:
    downloader = YtDlpMediaDownloader(socket_timeout_seconds=17)
    captured: list[str] = []

    def fake_run(args: list[str], **kwargs: object) -> bytes:
        captured.extend(args)
        return json.dumps(
            {"id": VIDEO_ID, "formats": [{"format_id": "140", "ext": "m4a", "acodec": "aac"}]}
        ).encode()

    monkeypatch.setattr(downloader, "_run", fake_run)

    downloader.discover_formats(VIDEO_ID)

    assert "--skip-download" in captured
    assert "--no-playlist" in captured
    assert "--ignore-config" in captured
    assert "--match-filter" in captured
    assert "live_status != is_live" in captured
    assert "--cookies" not in captured
    assert "--username" not in captured


def test_video_download_requests_exact_planned_stream_ids(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    downloader = YtDlpMediaDownloader()
    captured: list[str] = []

    def fake_run(args: list[str], **kwargs: object) -> bytes:
        captured.extend(args)
        (tmp_path / f"{VIDEO_ID}.137.mp4").write_bytes(b"video")
        (tmp_path / f"{VIDEO_ID}.140.m4a").write_bytes(b"audio")
        return b""

    monkeypatch.setattr(downloader, "_run", fake_run)

    result = downloader.download_video_streams(
        VIDEO_ID, plan(), tmp_path, is_cancelled=lambda: False
    )

    selector = captured[captured.index("--format") + 1]
    assert selector == "137,140"
    assert result.video_path.name.endswith(".137.mp4")
    assert result.audio_path is not None and result.audio_path.name.endswith(".140.m4a")


def test_audio_download_never_requests_a_video_format(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    downloader = YtDlpMediaDownloader()
    captured: list[str] = []

    def fake_run(args: list[str], **kwargs: object) -> bytes:
        captured.extend(args)
        (tmp_path / f"{VIDEO_ID}.251.webm").write_bytes(b"audio")
        return b""

    monkeypatch.setattr(downloader, "_run", fake_run)

    downloader.download_audio_stream(VIDEO_ID, "251", tmp_path, is_cancelled=lambda: False)

    assert captured[captured.index("--format") + 1] == "251"


JPEG = b"\xff\xd8\xff\xe0" + b"0" * 64


def test_thumbnail_is_fetched_over_http_without_starting_yt_dlp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import noxflow.adapters.media.ytdlp_media as module

    downloader = YtDlpMediaDownloader()
    urls: list[str] = []

    def fake_fetch(url: str) -> bytes | None:
        urls.append(url)
        return JPEG

    monkeypatch.setattr(module, "_fetch_thumbnail", fake_fetch)
    monkeypatch.setattr(
        downloader, "_run", lambda *a, **k: pytest.fail("yt-dlp não deve ser chamado")
    )

    path = downloader.download_thumbnail(VIDEO_ID, tmp_path, is_cancelled=lambda: False)

    assert path.name == f"{VIDEO_ID}.thumb.jpg"
    assert path.read_bytes() == JPEG
    assert urls == [f"https://i.ytimg.com/vi/{VIDEO_ID}/maxresdefault.jpg"]


def test_thumbnail_falls_back_to_hq_when_maxres_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import noxflow.adapters.media.ytdlp_media as module

    downloader = YtDlpMediaDownloader()
    urls: list[str] = []

    def fake_fetch(url: str) -> bytes | None:
        urls.append(url)
        return None if "maxres" in url else JPEG

    monkeypatch.setattr(module, "_fetch_thumbnail", fake_fetch)
    path = downloader.download_thumbnail(VIDEO_ID, tmp_path, is_cancelled=lambda: False)

    assert urls[-1].endswith("/hqdefault.jpg")
    assert path.read_bytes() == JPEG


def test_thumbnail_rejects_non_jpeg_payload(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import noxflow.adapters.media.ytdlp_media as module

    downloader = YtDlpMediaDownloader()
    monkeypatch.setattr(module, "_fetch_thumbnail", lambda url: b"<html>erro</html>")

    with pytest.raises(MediaError) as raised:
        downloader.download_thumbnail(VIDEO_ID, tmp_path, is_cancelled=lambda: False)
    assert raised.value.code is MediaErrorCode.THUMBNAIL_FAILED


def test_cancelled_operation_does_not_start_subprocess(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    downloader = YtDlpMediaDownloader()
    called = False

    def fake_run(*args: object, **kwargs: object) -> bytes:
        nonlocal called
        called = True
        return b""

    monkeypatch.setattr(downloader, "_run", fake_run)

    with pytest.raises(MediaError) as raised:
        downloader.download_audio_stream(VIDEO_ID, "251", tmp_path, is_cancelled=lambda: True)

    assert raised.value.code is MediaErrorCode.CANCELLED
    assert called is False


def test_existing_staging_file_prevents_silent_overwrite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    downloader = YtDlpMediaDownloader()
    (tmp_path / f"{VIDEO_ID}.existing.webm").write_bytes(b"owned")
    monkeypatch.setattr(downloader, "_run", lambda *args, **kwargs: b"")

    with pytest.raises(MediaError) as raised:
        downloader.download_audio_stream(VIDEO_ID, "251", tmp_path, is_cancelled=lambda: False)

    assert raised.value.code is MediaErrorCode.DESTINATION_UNAVAILABLE


def test_multistream_progress_aggregates_bytes_without_regressing() -> None:
    reported: list[DownloadProgress] = []
    aggregate = _DownloadProgressAggregator(("137", "140"), reported.append)

    for line in (
        b"noxflow-progress:137|40|100|None|20|3\n",
        b"noxflow-progress:137|100|100|None|20|0\n",
        b"noxflow-progress:140|5|50|None|10|5\n",
        b"noxflow-progress:140|50|50|None|10|0\n",
    ):
        sample = _parse_progress(line)
        assert sample is not None
        aggregate.report(sample)

    assert [item.downloaded_bytes for item in reported] == [40, 100, 105, 150]
    assert [item.total_bytes for item in reported] == [None, None, 150, 150]
    assert reported[-1].fraction == 1.0


def test_progress_aggregation_ignores_duplicate_and_out_of_order_samples() -> None:
    reported: list[DownloadProgress] = []
    aggregate = _DownloadProgressAggregator(("137", "140"), reported.append)

    for line in (
        b"noxflow-progress:137|100|100|None|20|0\n",
        b"noxflow-progress:140|20|50|None|10|3\n",
        b"noxflow-progress:137|90|100|None|20|1\n",
        b"noxflow-progress:140|10|50|None|10|4\n",
    ):
        sample = _parse_progress(line)
        assert sample is not None
        aggregate.report(sample)

    assert [item.downloaded_bytes for item in reported] == [100, 120]
    assert [item.fraction for item in reported] == [None, 0.8]

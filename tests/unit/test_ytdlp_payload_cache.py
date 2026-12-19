from __future__ import annotations

import json
from typing import Any

import pytest

from noxflow.adapters.media.ytdlp_media import YtDlpMediaDownloader
from noxflow.adapters.media.ytdlp_payload_cache import YtDlpPayloadCache

VIDEO_ID = "kD9pbFq3ljg"


class _Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def _payload(video_id: str = VIDEO_ID) -> dict[str, Any]:
    return {
        "id": video_id,
        "title": "Menino Triste",
        "formats": [
            {
                "format_id": "140",
                "ext": "m4a",
                "vcodec": "none",
                "acodec": "mp4a.40.2",
                "abr": 129.6,
            }
        ],
    }


def test_cache_entry_is_single_use() -> None:
    cache = YtDlpPayloadCache()
    cache.put(VIDEO_ID, _payload())

    assert cache.take(VIDEO_ID) == _payload()
    assert cache.take(VIDEO_ID) is None


def test_cache_entry_expires_after_ttl() -> None:
    clock = _Clock()
    cache = YtDlpPayloadCache(ttl_seconds=60.0, clock=clock)
    cache.put(VIDEO_ID, _payload())

    clock.now += 61.0

    assert cache.take(VIDEO_ID) is None


def test_cache_rejects_non_positive_ttl() -> None:
    with pytest.raises(ValueError):
        YtDlpPayloadCache(ttl_seconds=0)


def test_discover_formats_reuses_cached_payload_without_spawning(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cache = YtDlpPayloadCache()
    cache.put(VIDEO_ID, _payload())

    def _forbidden(self: YtDlpMediaDownloader, args: list[str], **_: object) -> bytes:
        raise AssertionError("yt-dlp não deveria ser chamado quando o payload está em cache")

    monkeypatch.setattr(YtDlpMediaDownloader, "_run", _forbidden)

    formats = YtDlpMediaDownloader(payload_cache=cache).discover_formats(VIDEO_ID)

    assert [item.format_id for item in formats] == ["140"]
    assert cache.take(VIDEO_ID) is None


def test_discover_formats_calls_yt_dlp_when_cache_is_empty(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[list[str]] = []

    def _fake_run(self: YtDlpMediaDownloader, args: list[str], **_: object) -> bytes:
        calls.append(args)
        return json.dumps(_payload()).encode("utf-8")

    monkeypatch.setattr(YtDlpMediaDownloader, "_run", _fake_run)

    formats = YtDlpMediaDownloader(payload_cache=YtDlpPayloadCache()).discover_formats(VIDEO_ID)

    assert len(calls) == 1
    assert [item.format_id for item in formats] == ["140"]

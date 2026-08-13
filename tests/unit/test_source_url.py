from __future__ import annotations

import pytest

from noxflow.domain.source import SourceKind
from noxflow.domain.source_url import (
    SourceUrlError,
    VideoUrl,
    VideoUrlErrorCode,
    classify,
    parse,
)


@pytest.mark.parametrize(
    ("raw", "kind"),
    [
        ("https://www.youtube.com/watch?v=dQw4w9WgXcQ", SourceKind.VIDEO),
        ("https://youtu.be/dQw4w9WgXcQ", SourceKind.VIDEO),
        ("https://m.youtube.com/watch?v=dQw4w9WgXcQ", SourceKind.VIDEO),
        ("https://www.youtube.com/shorts/dQw4w9WgXcQ", SourceKind.VIDEO),
        ("https://www.youtube.com/playlist?list=PLtest123abc", SourceKind.PLAYLIST),
        ("https://www.youtube.com/channel/UCabcdefghijklmnopqrstuv", SourceKind.CHANNEL),
        ("https://www.youtube.com/@some_handle", SourceKind.CHANNEL),
        ("https://www.youtube.com/c/custom-name", SourceKind.CHANNEL),
        ("https://www.youtube.com/user/old_name", SourceKind.CHANNEL),
    ],
)
def test_classify_returns_correct_kind(raw: str, kind: SourceKind) -> None:
    assert classify(raw) is kind


@pytest.mark.parametrize(
    "raw",
    [
        "https://evil.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://example.com/watch?v=dQw4w9WgXcQ",
        "https://user:pass@youtube.com/watch?v=dQw4w9WgXcQ",
        "https://youtube.com:444/watch?v=dQw4w9WgXcQ",
        "https://youtube.com/results?search_query=x",
    ],
)
def test_classify_rejects_unsupported_or_invalid(raw: str) -> None:
    assert classify(raw) is None


def test_parse_returns_video_ref() -> None:
    ref = parse("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert ref.kind is SourceKind.VIDEO
    assert ref.external_id == "dQw4w9WgXcQ"
    assert ref.canonical_url == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def test_parse_returns_playlist_ref() -> None:
    ref = parse("https://www.youtube.com/playlist?list=PLabc123def456")
    assert ref.kind is SourceKind.PLAYLIST
    assert ref.external_id == "PLabc123def456"
    assert ref.canonical_url == "https://www.youtube.com/playlist?list=PLabc123def456"


def test_parse_returns_channel_ref() -> None:
    ref = parse("https://www.youtube.com/channel/UCabcdefghijklmnopqrstuv")
    assert ref.kind is SourceKind.CHANNEL
    assert ref.external_id == "UCabcdefghijklmnopqrstuv"


def test_parse_returns_channel_handle_ref() -> None:
    ref = parse("https://www.youtube.com/@my_channel")
    assert ref.kind is SourceKind.CHANNEL
    assert ref.external_id == "@my_channel"
    assert ref.canonical_url == "https://www.youtube.com/@my_channel"


def test_parse_rejects_empty_and_malformed() -> None:
    with pytest.raises(SourceUrlError):
        parse("")
    with pytest.raises(SourceUrlError):
        parse("one two three")


def test_parse_rejects_credentials_and_ports() -> None:
    with pytest.raises(SourceUrlError) as error:
        parse("https://user:pwd@youtube.com/playlist?list=PLtest123")
    assert error.value.code is VideoUrlErrorCode.INVALID
    with pytest.raises(SourceUrlError) as error:
        parse("https://youtube.com:444/playlist?list=PLtest123")
    assert error.value.code is VideoUrlErrorCode.INVALID


def test_parse_rejects_wrong_host() -> None:
    with pytest.raises(SourceUrlError) as error:
        parse("https://evil.youtube.com.evil.invalid/playlist?list=PLtest123")
    assert error.value.code is VideoUrlErrorCode.UNSUPPORTED


def test_parse_rejects_long_url() -> None:
    with pytest.raises(SourceUrlError) as error:
        parse("https://youtube.com/playlist?list=PLtest123&x=" + "a" * 2_100)
    assert error.value.code is VideoUrlErrorCode.INVALID


def test_classify_long_url_returns_none() -> None:
    """classify never raises; returns None for malformed/long URLs."""
    assert classify("https://youtube.com/" + "x" * 2_100) is None


def test_video_url_parse_still_works() -> None:
    """M2 VideoUrl.parse must continue to work unchanged."""
    parsed = VideoUrl.parse("https://www.youtube.com/watch?v=dQw4w9WgXcQ")
    assert parsed.normalized == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"

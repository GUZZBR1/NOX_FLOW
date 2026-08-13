from noxflow_probe.models import SourceKind
from noxflow_probe.url_classifier import classify_url, confirm_kind


def test_common_video_urls() -> None:
    assert classify_url("https://youtu.be/abc123").kind is SourceKind.VIDEO
    assert classify_url("https://www.youtube.com/watch?v=abc123").kind is SourceKind.VIDEO
    assert classify_url("https://youtube.com/shorts/abc123").kind is SourceKind.VIDEO


def test_playlist_and_channel_urls() -> None:
    assert classify_url("https://youtube.com/playlist?list=PL123").kind is SourceKind.PLAYLIST
    assert classify_url("https://youtube.com/channel/UC123/videos").kind is SourceKind.CHANNEL
    assert classify_url("https://youtube.com/@canal/videos").kind is SourceKind.CHANNEL


def test_ambiguous_watch_playlist_requires_confirmation() -> None:
    result = classify_url("https://youtube.com/watch?v=abc&list=PL123")
    assert result.kind is SourceKind.AMBIGUOUS
    assert result.needs_confirmation
    confirmed = confirm_kind({"_type": "video", "id": "abc", "duration": 10}, result)
    assert confirmed.kind is SourceKind.VIDEO


def test_invalid_and_unsupported_urls() -> None:
    assert classify_url("not a url").kind is SourceKind.INVALID
    assert classify_url("https://example.com/video").kind is SourceKind.UNSUPPORTED

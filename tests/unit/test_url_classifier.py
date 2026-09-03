from noxflow_probe.models import SourceKind
from noxflow_probe.url_classifier import classify_url, confirm_kind


def test_common_video_urls() -> None:
    assert classify_url("https://youtu.be/dQw4w9WgXcQ").kind is SourceKind.VIDEO
    assert classify_url("https://www.youtube.com/watch?v=dQw4w9WgXcQ").kind is SourceKind.VIDEO
    assert classify_url("https://youtube.com/shorts/dQw4w9WgXcQ").kind is SourceKind.VIDEO


def test_playlist_and_channel_urls() -> None:
    assert classify_url("https://youtube.com/playlist?list=PL123").kind is SourceKind.PLAYLIST
    assert (
        classify_url("https://youtube.com/channel/UCabcdefghijklmnopqrstuv/videos").kind
        is SourceKind.CHANNEL
    )
    assert classify_url("https://youtube.com/@canal/videos").kind is SourceKind.CHANNEL


def test_watch_playlist_is_deterministically_video() -> None:
    result = classify_url("https://youtube.com/watch?v=dQw4w9WgXcQ&list=PL123")
    assert result.kind is SourceKind.VIDEO
    assert not result.needs_confirmation
    confirmed = confirm_kind({"_type": "video", "id": "dQw4w9WgXcQ", "duration": 10}, result)
    assert confirmed.kind is SourceKind.VIDEO


def test_probe_and_domain_policy_agree_for_required_matrix() -> None:
    from noxflow.domain.source_url import classify as domain_classify

    urls = [
        "https://youtube.com/watch?v=dQw4w9WgXcQ",
        "https://youtube.com/watch?list=PL123&v=dQw4w9WgXcQ",
        "https://youtube.com/watch?list=PL123",
        "https://youtube.com/playlist?list=PL123",
        "https://youtu.be/dQw4w9WgXcQ",
        "https://youtu.be/dQw4w9WgXcQ?list=PL123",
        "https://youtube.com/shorts/dQw4w9WgXcQ",
        "https://youtube.com/embed/dQw4w9WgXcQ",
        "https://youtube.com/live/dQw4w9WgXcQ",
        "https://youtube.com/channel/UCabcdefghijklmnopqrstuv/videos",
        "https://youtube.com/@canal/videos",
        "  youtube.com/watch?v=dQw4w9WgXcQ  ",
    ]

    for url in urls:
        expected = domain_classify(url)
        assert expected is not None
        assert classify_url(url).kind.value == expected.value


def test_repeated_routing_parameters_are_invalid() -> None:
    assert (
        classify_url("https://youtube.com/watch?v=dQw4w9WgXcQ&v=abcdefghijk").kind
        is SourceKind.INVALID
    )
    assert (
        classify_url("https://youtube.com/playlist?list=PLone&list=PLtwo").kind
        is SourceKind.INVALID
    )
    assert (
        classify_url("https://youtube.com/watch?v=dQw4w9WgXcQ&list=PLone&list=PLtwo").kind
        is SourceKind.INVALID
    )


def test_invalid_and_unsupported_urls() -> None:
    assert classify_url("not a url").kind is SourceKind.INVALID
    assert classify_url("https://example.com/video").kind is SourceKind.UNSUPPORTED

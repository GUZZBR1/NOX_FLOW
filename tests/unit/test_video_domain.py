import pytest

from noxflow.domain.errors import ValidationError
from noxflow.domain.video import (
    Availability,
    LiveStatus,
    VideoMetadata,
    VideoUrl,
    VideoUrlError,
    VideoUrlErrorCode,
)


@pytest.mark.parametrize(
    "raw",
    [
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "youtu.be/dQw4w9WgXcQ",
        "https://m.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://music.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://www.youtube.com/shorts/dQw4w9WgXcQ",
        "https://www.youtube.com/live/dQw4w9WgXcQ",
        "https://www.youtube.com/embed/dQw4w9WgXcQ",
    ],
)
def test_valid_video_urls_normalize(raw: str) -> None:
    assert VideoUrl.parse(raw).normalized == "https://www.youtube.com/watch?v=dQw4w9WgXcQ"


def test_query_and_fragment_are_not_retained() -> None:
    raw = "youtube.com/watch?v=dQw4w9WgXcQ&list=abc#part"
    parsed = VideoUrl.parse(raw)
    assert parsed.normalized.endswith("v=dQw4w9WgXcQ")
    assert parsed.provided == raw


def test_standard_ports_are_normalized() -> None:
    assert VideoUrl.parse("https://youtube.com:443/watch?v=dQw4w9WgXcQ").normalized.startswith(
        "https://www.youtube.com/"
    )


@pytest.mark.parametrize("raw", ["", "   ", "one two", "texto", "ftp://youtube.com/watch?v=x"])
def test_invalid_input_is_typed(raw: str) -> None:
    with pytest.raises(VideoUrlError) as error:
        VideoUrl.parse(raw)
    assert isinstance(error.value.code, VideoUrlErrorCode)


@pytest.mark.parametrize(
    "raw",
    [
        "https://evil.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://youtube.com.evil.invalid/watch?v=dQw4w9WgXcQ",
        "https://example.com/watch?v=dQw4w9WgXcQ",
        "https://user:pass@youtube.com/watch?v=dQw4w9WgXcQ",
        "https://youtube.com:444/watch?v=dQw4w9WgXcQ",
        "https://youtube.com/playlist?list=abc",
        "https://youtube.com/channel/abc",
        "https://youtube.com/@abc",
        "https://youtube.com/results?search_query=x",
        "https://youtube.com/watch?v=ééééééééééé",
    ],
)
def test_unsupported_or_invalid_routes_rejected(raw: str) -> None:
    with pytest.raises(VideoUrlError):
        VideoUrl.parse(raw)


def test_repr_does_not_expose_url_or_id() -> None:
    assert "dQw4w9WgXcQ" not in repr(VideoUrl.parse("youtu.be/dQw4w9WgXcQ"))


def test_long_or_multiple_urls_are_rejected() -> None:
    with pytest.raises(VideoUrlError) as long_error:
        VideoUrl.parse("https://youtube.com/watch?v=dQw4w9WgXcQ&x=" + "a" * 2_100)
    assert long_error.value.code is VideoUrlErrorCode.INVALID
    with pytest.raises(VideoUrlError):
        VideoUrl.parse("https://youtu.be/dQw4w9WgXcQ\nhttps://youtu.be/abcdefghijk")


@pytest.mark.parametrize(
    "raw",
    [
        "https://youtube.com/playlist?list=abc",
        "https://youtube.com/channel/abc",
        "https://youtube.com/@abc",
        "https://youtube.com/results?search_query=x",
    ],
)
def test_multi_item_routes_have_later_stage_error(raw: str) -> None:
    with pytest.raises(VideoUrlError) as captured:
        VideoUrl.parse(raw)
    assert captured.value.code is VideoUrlErrorCode.LATER_STAGE


def test_metadata_optionals_and_duration() -> None:
    assert VideoMetadata("dQw4w9WgXcQ", "T").duration_formatted is None
    assert VideoMetadata("dQw4w9WgXcQ", "T", duration_seconds=3661).duration_formatted == "1:01:01"
    metadata = VideoMetadata(
        "dQw4w9WgXcQ", title="T", availability=Availability.PUBLIC, live_status=LiveStatus.COMPLETED
    )
    assert metadata.title == "T"


def test_metadata_validates_required_fields_and_summarizes_description() -> None:
    with pytest.raises(ValidationError):
        VideoMetadata("invalid", "T")
    with pytest.raises(ValidationError):
        VideoMetadata("dQw4w9WgXcQ", "   ")
    with pytest.raises(ValidationError):
        VideoMetadata("dQw4w9WgXcQ", "T", duration_seconds=float("inf"))
    metadata = VideoMetadata("dQw4w9WgXcQ", "T", description="word  \n word " + "x" * 300)
    assert metadata.description_summary is not None
    assert "\n" not in metadata.description_summary
    assert len(metadata.description_summary) == 280

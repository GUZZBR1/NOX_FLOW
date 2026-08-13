from __future__ import annotations

import itertools

import pytest

from noxflow.application.format_planner import FormatPlanner
from noxflow.domain.media import (
    MediaError,
    MediaErrorCode,
    MediaFormat,
    MP3Bitrate,
    MP3Profile,
    VideoProfile,
    VideoProfileRequest,
)


def media_format(
    format_id: str,
    *,
    ext: str,
    height: int | None = None,
    fps: float | None = None,
    vcodec: str | None = None,
    acodec: str | None = None,
    dynamic_range: str | None = None,
    size: int | None = None,
    approximate_size: int | None = None,
    video_bitrate: float | None = None,
    audio_bitrate: float | None = None,
) -> MediaFormat:
    return MediaFormat(
        format_id=format_id,
        ext=ext,
        width=height * 16 // 9 if height else None,
        height=height,
        fps=fps,
        video_codec=vcodec,
        audio_codec=acodec,
        dynamic_range=dynamic_range,
        filesize=size,
        filesize_approx=approximate_size,
        video_bitrate_kbps=video_bitrate,
        audio_bitrate_kbps=audio_bitrate,
    )


@pytest.fixture
def realistic_formats() -> tuple[MediaFormat, ...]:
    return (
        media_format("137", ext="mp4", height=1080, fps=30, vcodec="avc1.640028", size=1000),
        media_format("399", ext="mp4", height=1080, fps=60, vcodec="av01.0.08M", size=1100),
        media_format("248", ext="webm", height=1080, fps=60, vcodec="vp9", size=1200),
        media_format(
            "22", ext="mp4", height=720, fps=30, vcodec="avc1.64001F", acodec="mp4a.40.2", size=800
        ),
        media_format(
            "18", ext="mp4", height=480, fps=30, vcodec="avc1.42001E", acodec="mp4a.40.2", size=500
        ),
        media_format(
            "401",
            ext="mp4",
            height=2160,
            fps=60,
            vcodec="av01.0.12M",
            dynamic_range="HDR10",
            size=4000,
        ),
        media_format("140", ext="m4a", acodec="mp4a.40.2", size=100, audio_bitrate=129),
        media_format("251", ext="webm", acodec="opus", size=120, audio_bitrate=160),
    )


def test_compatibility_profile_selects_h264_at_or_below_1080p(
    realistic_formats: tuple[MediaFormat, ...],
) -> None:
    plan = FormatPlanner().plan(realistic_formats, VideoProfileRequest())

    assert (plan.video_format_id, plan.audio_format_id, plan.output_container) == (
        "137",
        "140",
        "mp4",
    )


def test_best_available_selects_real_highest_quality(
    realistic_formats: tuple[MediaFormat, ...],
) -> None:
    plan = FormatPlanner().plan(realistic_formats, VideoProfileRequest(VideoProfile.BEST_AVAILABLE))

    assert (plan.video_format_id, plan.target_height) == ("401", 2160)


def test_resolution_profile_never_falls_back_to_lower_height(
    realistic_formats: tuple[MediaFormat, ...],
) -> None:
    with pytest.raises(MediaError) as raised:
        FormatPlanner().plan(
            realistic_formats,
            VideoProfileRequest(VideoProfile.RESOLUTION, target_height=1440),
        )

    assert raised.value.code is MediaErrorCode.QUALITY_UNAVAILABLE


def test_resolution_profile_distinguishes_1080p60_from_1080p30(
    realistic_formats: tuple[MediaFormat, ...],
) -> None:
    plan = FormatPlanner().plan(
        realistic_formats,
        VideoProfileRequest(VideoProfile.RESOLUTION, target_height=1080),
    )

    assert plan.video_format_id == "399"


def test_best_available_preserves_hdr_source(
    realistic_formats: tuple[MediaFormat, ...],
) -> None:
    plan = FormatPlanner().plan(realistic_formats, VideoProfileRequest(VideoProfile.BEST_AVAILABLE))

    assert plan.video_format_id == "401"
    assert plan.needs_video_transcode is False


def test_best_available_uses_webm_for_vp9_and_opus() -> None:
    formats = (
        media_format("248", ext="webm", height=1080, vcodec="vp9"),
        media_format("251", ext="webm", acodec="opus"),
    )

    plan = FormatPlanner().plan(formats, VideoProfileRequest(VideoProfile.BEST_AVAILABLE))

    assert (plan.output_container, plan.needs_merge, plan.needs_remux) == ("webm", True, False)


def test_best_available_uses_mkv_for_incompatible_stream_container_pair() -> None:
    formats = (
        media_format("h264", ext="mp4", height=2160, vcodec="h264"),
        media_format("opus", ext="webm", acodec="opus"),
    )

    plan = FormatPlanner().plan(formats, VideoProfileRequest(VideoProfile.BEST_AVAILABLE))

    assert (plan.output_container, plan.needs_remux, plan.needs_video_transcode) == (
        "mkv",
        True,
        False,
    )


def test_compatibility_profile_marks_vp9_transcode_before_processing() -> None:
    formats = (
        media_format("vp9", ext="webm", height=1080, vcodec="vp9"),
        media_format("aac", ext="m4a", acodec="aac"),
    )

    plan = FormatPlanner().plan(formats, VideoProfileRequest())

    assert plan.needs_video_transcode is True
    assert any("recodificação" in warning for warning in plan.warnings)


def test_compatibility_profile_converts_opus_audio_without_reencoding_h264_video() -> None:
    formats = (
        media_format("h264", ext="mp4", height=1080, vcodec="h264"),
        media_format("opus", ext="webm", acodec="opus"),
    )

    plan = FormatPlanner().plan(formats, VideoProfileRequest())

    assert plan.needs_video_transcode is False
    assert plan.needs_audio_transcode is True
    assert plan.output_container == "mp4"


def test_progressive_mp4_needs_no_merge_remux_or_transcode() -> None:
    formats = (media_format("22", ext="mp4", height=720, vcodec="h264", acodec="aac", size=800),)

    plan = FormatPlanner().plan(formats, VideoProfileRequest())

    assert (plan.needs_merge, plan.needs_remux, plan.needs_video_transcode) == (
        False,
        False,
        False,
    )


def test_separate_stream_estimate_is_conservative_and_not_exact() -> None:
    formats = (
        media_format("video", ext="mp4", height=1080, vcodec="h264", size=1000),
        media_format("audio", ext="m4a", acodec="aac", size=100),
    )

    plan = FormatPlanner().plan(formats, VideoProfileRequest())

    assert plan.estimated_size_bytes == 1122
    assert plan.estimated_size_is_exact is False


def test_unknown_stream_size_remains_unknown() -> None:
    formats = (
        media_format("video", ext="mp4", height=1080, vcodec="h264"),
        media_format("audio", ext="m4a", acodec="aac", size=100),
    )

    plan = FormatPlanner().plan(formats, VideoProfileRequest())

    assert plan.estimated_size_bytes is None
    assert plan.estimated_size_is_exact is False


def test_planner_result_is_independent_of_external_payload_order(
    realistic_formats: tuple[MediaFormat, ...],
) -> None:
    planner = FormatPlanner()
    request = VideoProfileRequest(VideoProfile.BEST_AVAILABLE)
    expected = planner.plan(realistic_formats, request)

    observed = {
        planner.plan(permutation, request)
        for permutation in itertools.islice(itertools.permutations(realistic_formats), 128)
    }

    assert observed == {expected}


def test_available_heights_only_lists_producible_real_resolutions() -> None:
    formats = (
        media_format("1080", ext="mp4", height=1080, vcodec="h264"),
        media_format("720", ext="mp4", height=720, vcodec="h264", acodec="aac"),
    )

    assert FormatPlanner().available_heights(formats) == (720,)


def test_best_audio_does_not_select_progressive_video() -> None:
    formats = (
        media_format("progressive", ext="mp4", height=720, vcodec="h264", acodec="aac"),
        media_format("audio", ext="webm", acodec="opus", audio_bitrate=160),
    )

    assert FormatPlanner().best_audio(formats).format_id == "audio"


@pytest.mark.parametrize("bitrate", tuple(MP3Bitrate))
def test_mp3_profile_accepts_only_declared_bitrates(bitrate: MP3Bitrate) -> None:
    assert MP3Profile(bitrate).bitrate is bitrate


def test_mp3_profile_defaults_to_192_kbps_with_thumbnail_enabled() -> None:
    profile = MP3Profile()

    assert profile.bitrate is MP3Bitrate.KBPS_192
    assert profile.embed_thumbnail is True

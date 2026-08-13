from pathlib import Path

from noxflow_probe.media_probe import (
    build_ffmpeg_merge_args,
    build_ffprobe_args,
    video_format_selector,
)


def test_builds_safe_argument_lists() -> None:
    merge = build_ffmpeg_merge_args(
        "ffmpeg", Path("video track.mp4"), Path("audio.m4a"), Path("final.mp4")
    )
    assert merge == [
        "ffmpeg",
        "-nostdin",
        "-y",
        "-i",
        "video track.mp4",
        "-i",
        "audio.m4a",
        "-c",
        "copy",
        "final.mp4",
    ]
    assert build_ffprobe_args("ffprobe", Path("x.mp4"))[-1] == "x.mp4"
    assert "[height<=1080]" in video_format_selector()


def test_video_selectors_can_force_progressive_or_separate() -> None:
    progressive = video_format_selector(360, "progressive")
    separate = video_format_selector(144, "separate")
    assert progressive == "best[height<=360][vcodec!=none][acodec!=none]"
    assert separate == "bestvideo[height<=144]+bestaudio"

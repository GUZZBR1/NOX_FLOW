from __future__ import annotations

import subprocess
from datetime import date
from pathlib import Path

import pytest

from noxflow.adapters.media.ffmpeg import FFmpegMediaProcessor, _normalize_probe
from noxflow.domain.media import (
    MediaError,
    MediaErrorCode,
    MediaMetadata,
    MP3Bitrate,
    MP3Profile,
    VideoOutputPlan,
    VideoProfile,
)
from noxflow.ports.media_processing import (
    MediaExpectation,
    MediaKind,
    MediaProcessingRequest,
    ThumbnailFailurePolicy,
)


@pytest.fixture
def processor(ffmpeg_tools: tuple[Path, Path]) -> FFmpegMediaProcessor:
    ffmpeg, ffprobe = ffmpeg_tools
    return FFmpegMediaProcessor(
        ffmpeg_command=str(ffmpeg),
        ffprobe_command=str(ffprobe),
        processing_timeout_seconds=30,
        probe_timeout_seconds=10,
    )


@pytest.fixture
def synthetic_inputs(tmp_path: Path, ffmpeg_tools: tuple[Path, Path]) -> dict[str, Path]:
    ffmpeg, _ = ffmpeg_tools
    video = tmp_path / "video.mp4"
    vp9 = tmp_path / "video.webm"
    audio = tmp_path / "audio.m4a"
    cover = tmp_path / "cover.jpg"
    commands = (
        [
            str(ffmpeg),
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:s=160x90:r=25:d=1",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-y",
            str(video),
        ],
        [
            str(ffmpeg),
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=green:s=160x90:r=25:d=1",
            "-an",
            "-c:v",
            "libvpx-vp9",
            "-crf",
            "35",
            "-b:v",
            "0",
            "-y",
            str(vp9),
        ],
        [
            str(ffmpeg),
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=1000:sample_rate=44100:duration=1",
            "-vn",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-y",
            str(audio),
        ],
        [
            str(ffmpeg),
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=64x64:d=0.04",
            "-frames:v",
            "1",
            "-y",
            str(cover),
        ],
    )
    for command in commands:
        subprocess.run(command, check=True, timeout=30)
    return {"video": video, "vp9": vp9, "audio": audio, "cover": cover}


def video_plan(*, transcode: bool = False) -> VideoOutputPlan:
    return VideoOutputPlan(
        VideoProfile.RESOLUTION,
        90,
        "video",
        "audio",
        "mp4",
        True,
        False,
        transcode,
        None,
        False,
    )


def test_audio_transcode_args_keep_video_stream_copy(
    processor: FFmpegMediaProcessor, synthetic_inputs: dict[str, Path], tmp_path: Path
) -> None:
    plan = VideoOutputPlan(
        VideoProfile.RESOLUTION,
        90,
        "video",
        "audio",
        "mp4",
        True,
        False,
        False,
        None,
        False,
        needs_audio_transcode=True,
    )
    request = MediaProcessingRequest(
        synthetic_inputs["video"],
        tmp_path / "audio-transcode.mp4",
        video_plan=plan,
        audio_input_path=synthetic_inputs["audio"],
    )

    args = processor._video_args(Path("/tmp/noxflow-ffmpeg/ffmpeg"), request)

    assert args[args.index("-c:v") + 1] == "copy"
    assert args[args.index("-c:a") + 1] == "aac"


def metadata() -> MediaMetadata:
    return MediaMetadata(
        "abcdefghijk",
        "Ação 🎧 日本語 العربية e\u0301",
        "Canal ç",
        date(2026, 8, 12),
        "https://www.youtube.com/watch?v=abcdefghijk",
        1.0,
    )


def test_preflight_uses_controlled_ffmpeg_and_ffprobe(
    processor: FFmpegMediaProcessor, ffmpeg_tools: tuple[Path, Path]
) -> None:
    result = processor.preflight()

    assert (result.ffmpeg_path, result.ffprobe_path) == ffmpeg_tools


def test_merge_uses_stream_copy_and_produces_valid_audio_video(
    processor: FFmpegMediaProcessor, synthetic_inputs: dict[str, Path], tmp_path: Path
) -> None:
    output = tmp_path / "merged.mp4"
    result = processor.process(
        MediaProcessingRequest(
            synthetic_inputs["video"],
            output,
            video_plan=video_plan(),
            audio_input_path=synthetic_inputs["audio"],
        )
    )

    inspection = processor.verify(
        result.path,
        MediaExpectation(
            MediaKind.VIDEO,
            "mp4",
            expected_duration_seconds=1,
            expected_video_codec="h264",
            expected_audio_codec="aac",
        ),
    )
    assert inspection.valid, inspection.failures


def test_merge_without_transcode_preserves_video_codec(
    processor: FFmpegMediaProcessor, synthetic_inputs: dict[str, Path], tmp_path: Path
) -> None:
    output = tmp_path / "copy.mp4"
    result = processor.process(
        MediaProcessingRequest(
            synthetic_inputs["video"],
            output,
            video_plan=video_plan(),
            audio_input_path=synthetic_inputs["audio"],
        )
    )

    inspection = processor.verify(
        result.path,
        MediaExpectation(MediaKind.VIDEO, "mp4", expected_video_codec="h264"),
    )
    assert inspection.valid


def test_explicit_transcode_converts_vp9_to_h264(
    processor: FFmpegMediaProcessor, synthetic_inputs: dict[str, Path], tmp_path: Path
) -> None:
    output = tmp_path / "transcoded.mp4"
    result = processor.process(
        MediaProcessingRequest(
            synthetic_inputs["vp9"],
            output,
            video_plan=video_plan(transcode=True),
            audio_input_path=synthetic_inputs["audio"],
        )
    )

    inspection = processor.verify(
        result.path,
        MediaExpectation(
            MediaKind.VIDEO,
            "mp4",
            expected_video_codec="h264",
            expected_audio_codec="aac",
        ),
    )
    assert inspection.valid, inspection.failures


@pytest.mark.parametrize("bitrate", tuple(MP3Bitrate))
def test_mp3_all_supported_bitrates_are_verified(
    processor: FFmpegMediaProcessor,
    synthetic_inputs: dict[str, Path],
    tmp_path: Path,
    bitrate: MP3Bitrate,
) -> None:
    output = tmp_path / f"audio-{int(bitrate)}.mp3"
    request = MediaProcessingRequest(
        synthetic_inputs["audio"],
        output,
        mp3_profile=MP3Profile(bitrate, embed_thumbnail=False),
        metadata=metadata(),
    )

    result = processor.process(request)
    inspection = processor.verify(
        result.path,
        MediaExpectation(
            MediaKind.MP3,
            "mp3",
            expected_duration_seconds=1,
            mp3_bitrate=bitrate,
            metadata=metadata(),
        ),
    )
    assert inspection.valid, inspection.failures


def test_mp3_metadata_preserves_controlled_unicode_values(
    processor: FFmpegMediaProcessor, synthetic_inputs: dict[str, Path], tmp_path: Path
) -> None:
    output = tmp_path / "metadata.mp3"
    result = processor.process(
        MediaProcessingRequest(
            synthetic_inputs["audio"],
            output,
            mp3_profile=MP3Profile(embed_thumbnail=False),
            metadata=metadata(),
        )
    )

    inspection = processor.verify(
        result.path,
        MediaExpectation(
            MediaKind.MP3,
            "mp3",
            mp3_bitrate=MP3Bitrate.KBPS_192,
            metadata=metadata(),
        ),
    )
    assert inspection.valid, inspection.failures


def test_mp3_thumbnail_on_is_confirmed_by_ffprobe(
    processor: FFmpegMediaProcessor, synthetic_inputs: dict[str, Path], tmp_path: Path
) -> None:
    output = tmp_path / "cover.mp3"
    result = processor.process(
        MediaProcessingRequest(
            synthetic_inputs["audio"],
            output,
            mp3_profile=MP3Profile(),
            metadata=metadata(),
            thumbnail_path=synthetic_inputs["cover"],
        )
    )

    inspection = processor.verify(
        result.path,
        MediaExpectation(
            MediaKind.MP3,
            "mp3",
            expected_duration_seconds=1,
            mp3_bitrate=MP3Bitrate.KBPS_192,
            metadata=metadata(),
            expect_thumbnail=True,
        ),
    )
    assert result.thumbnail_embedded is True
    assert inspection.valid, inspection.failures
    assert inspection.probe is not None
    assert inspection.probe.duration_seconds >= 0.9


def test_mp3_thumbnail_off_has_no_attached_picture(
    processor: FFmpegMediaProcessor, synthetic_inputs: dict[str, Path], tmp_path: Path
) -> None:
    output = tmp_path / "no-cover.mp3"
    result = processor.process(
        MediaProcessingRequest(
            synthetic_inputs["audio"],
            output,
            mp3_profile=MP3Profile(embed_thumbnail=False),
            metadata=metadata(),
        )
    )

    inspection = processor.verify(
        result.path,
        MediaExpectation(
            MediaKind.MP3,
            "mp3",
            mp3_bitrate=MP3Bitrate.KBPS_192,
            metadata=metadata(),
            expect_thumbnail=False,
        ),
    )
    assert not any(stream.attached_picture for stream in inspection.probe.streams)  # type: ignore[union-attr]


def test_thumbnail_failure_warn_policy_falls_back_to_valid_mp3(
    processor: FFmpegMediaProcessor, synthetic_inputs: dict[str, Path], tmp_path: Path
) -> None:
    invalid_cover = tmp_path / "bad.jpg"
    invalid_cover.write_bytes(b"not-an-image")
    output = tmp_path / "fallback.mp3"

    result = processor.process(
        MediaProcessingRequest(
            synthetic_inputs["audio"],
            output,
            mp3_profile=MP3Profile(),
            metadata=metadata(),
            thumbnail_path=invalid_cover,
            thumbnail_failure_policy=ThumbnailFailurePolicy.WARN,
        )
    )

    assert result.thumbnail_embedded is False
    assert any("sem capa" in warning for warning in result.warnings)


def test_zero_byte_file_is_rejected(processor: FFmpegMediaProcessor, tmp_path: Path) -> None:
    empty = tmp_path / "empty.mp3"
    empty.touch()

    inspection = processor.verify(
        empty,
        MediaExpectation(MediaKind.MP3, "mp3", mp3_bitrate=MP3Bitrate.KBPS_192),
    )

    assert inspection.valid is False


def test_large_duration_mismatch_is_rejected(
    processor: FFmpegMediaProcessor, synthetic_inputs: dict[str, Path]
) -> None:
    inspection = processor.verify(
        synthetic_inputs["video"],
        MediaExpectation(
            MediaKind.VIDEO,
            "mp4",
            expected_duration_seconds=120,
            require_audio=False,
        ),
    )

    assert inspection.valid is False
    assert "duração final diverge significativamente da origem" in inspection.failures


@pytest.mark.parametrize(
    ("payload", "detail"),
    (
        (b"not-json", "JSON inválido"),
        (b"{}", "estrutura format/streams ausente"),
        (b'{"format":{"format_name":"mp3"},"streams":[]}', "duração positiva ausente"),
        (
            b'{"format":{"format_name":"mp3","duration":"bad"},"streams":[]}',
            "duração positiva ausente",
        ),
    ),
)
def test_ffprobe_parser_rejects_invalid_or_incomplete_payload(payload: bytes, detail: str) -> None:
    with pytest.raises(MediaError) as raised:
        _normalize_probe(payload, 1000)

    assert raised.value.code is MediaErrorCode.FFPROBE_FAILED
    assert raised.value.technical_detail == detail

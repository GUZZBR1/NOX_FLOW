from __future__ import annotations

from typing import Any

import pytest

from noxflow.domain.errors import ValidationError
from noxflow.domain.transcript import (
    TRANSCRIPT_SCHEMA_VERSION,
    SubtitleTrack,
    TrackType,
    Transcript,
    TranscriptAvailability,
    TranscriptError,
    TranscriptErrorCode,
    TranscriptFormat,
    TranscriptSegment,
)


def _segment(
    sequence: int = 1, start: float = 0, end: float = 1, text: str = "Olá"
) -> TranscriptSegment:
    return TranscriptSegment(sequence, start, end, text)


def test_public_enums_and_schema_are_stable() -> None:
    assert [item.value for item in TrackType] == ["manual", "automatic"]
    assert [item.value for item in TranscriptFormat] == ["txt", "markdown", "srt", "vtt", "json"]
    assert [item.value for item in TranscriptAvailability] == [
        "unknown",
        "available",
        "unavailable",
    ]
    assert TRANSCRIPT_SCHEMA_VERSION == "transcript_v1"
    assert {"TOOL_MISSING", "NO_SUBTITLES", "PARSE_FAILED", "INTERNAL"} <= {
        item.name for item in TranscriptErrorCode
    }


def test_subtitle_track_has_logical_stable_identity() -> None:
    first = SubtitleTrack(
        "dQw4w9WgXcQ", "pt-BR", "Português (Brasil)", TrackType.MANUAL, "vtt", "https://a"
    )
    refreshed = SubtitleTrack(
        "dQw4w9WgXcQ", "pt_br", "Português", TrackType.MANUAL, "srt", "https://changed"
    )
    automatic = SubtitleTrack(
        "dQw4w9WgXcQ", "pt-BR", "Português", TrackType.AUTOMATIC, "vtt", "https://a"
    )
    assert first.stable_key == refreshed.stable_key
    assert first.stable_key != automatic.stable_key


@pytest.mark.parametrize(
    ("start", "end"),
    [(-0.001, 1), (2, 1), (float("nan"), 1), (0, float("inf"))],
)
def test_segment_rejects_invalid_timestamps(start: float, end: float) -> None:
    with pytest.raises(ValidationError):
        _segment(start=start, end=end)


def test_segment_normalizes_whitespace_conservatively_and_keeps_unicode() -> None:
    segment = _segment(text="  Olá   ç  \r\n  日本語 👩🏽‍💻  \r\n")
    assert segment.text == "Olá ç\n日本語 👩🏽‍💻"
    assert _segment(start=1, end=1).start == _segment(start=1, end=1).end
    with pytest.raises(ValidationError):
        _segment(text=" \n\t ")


def test_transcript_requires_content_continuous_sequence_and_monotonic_start() -> None:
    base: dict[str, Any] = dict(
        video_id="dQw4w9WgXcQ",
        title="Título",
        url="https://youtu.be/dQw4w9WgXcQ",
        channel="Canal",
        language_code="pt-BR",
        language_name="Português (Brasil)",
        track_type=TrackType.MANUAL,
    )
    with pytest.raises(TranscriptError) as empty:
        Transcript(segments=(), **base)
    assert empty.value.code is TranscriptErrorCode.TRANSCRIPT_EMPTY
    with pytest.raises(ValidationError, match="contínua"):
        Transcript(segments=(_segment(sequence=2),), **base)
    with pytest.raises(ValidationError, match="ordem temporal"):
        Transcript(segments=(_segment(end=5), _segment(2, 0, 2)), **base)


def test_transcript_allows_legitimate_overlaps() -> None:
    transcript = Transcript(
        "dQw4w9WgXcQ",
        "Título",
        None,
        None,
        "pt",
        "Português",
        TrackType.AUTOMATIC,
        (_segment(end=3), _segment(2, 2, 4)),
    )
    assert len(transcript.segments) == 2


def test_typed_error_exposes_safe_and_technical_information() -> None:
    error = TranscriptError(
        TranscriptErrorCode.SOURCE_INVALID,
        "Fonte inválida.",
        technical_detail="fixture 7",
    )
    assert str(error) == "Fonte inválida."
    assert error.technical_detail == "fixture 7"

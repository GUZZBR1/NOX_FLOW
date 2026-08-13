from __future__ import annotations

import json
from typing import Any

import pytest

from noxflow.application.transcript_conversion import (
    convert_transcript,
    parse_srt,
    parse_vtt,
    validate_transcript_content,
)
from noxflow.domain.transcript import (
    TRANSCRIPT_SCHEMA_VERSION,
    TrackType,
    Transcript,
    TranscriptError,
    TranscriptErrorCode,
    TranscriptFormat,
    TranscriptSegment,
)

META: dict[str, Any] = {
    "video_id": "dQw4w9WgXcQ",
    "title": "Título *especial*",
    "url": "https://youtu.be/dQw4w9WgXcQ",
    "channel": "Canal #1",
    "language_code": "pt-BR",
    "language_name": "Português (Brasil)",
    "track_type": TrackType.MANUAL,
}


def _transcript() -> Transcript:
    return Transcript(
        **META,
        segments=(
            TranscriptSegment(1, 0, 1.2345, "Olá & mundo\n日本語 👋"),
            TranscriptSegment(2, 1.2345, 62.005, "العربية — кириллица e cafe\u0301"),
        ),
        source_format="vtt",
    )


def test_parse_vtt_handles_cue_ids_tags_entities_multiline_and_metadata_blocks() -> None:
    content = """WEBVTT

NOTE ignored
metadata only

cue-a
00:00:00.000 --> 00:00:01.250 align:start
<v Narrador>Olá &amp; <b>mundo</b><br>segunda linha

2
00:00:01.000 --> 00:00:02.000
日本語 👋
"""
    transcript = parse_vtt(content, **META)
    assert transcript.segments[0].text == "Olá & mundo\nsegunda linha"
    assert transcript.segments[1].text == "日本語 👋"
    assert transcript.segments[1].start < transcript.segments[0].end  # overlap preserved


def test_parse_srt_handles_bom_crlf_html_and_empty_cue() -> None:
    content = (
        "\ufeff1\r\n00:00:00,000 --> 00:00:01,001\r\n<i>Olá &amp; ç</i>\r\nlinha 2\r\n\r\n"
        "2\r\n00:00:01,001 --> 00:00:02,000\r\n   \r\n\r\n"
        "3\r\n00:00:02,000 --> 00:00:02,000\r\n終わり\r\n"
    )
    transcript = parse_srt(content, **META)
    assert [segment.sequence for segment in transcript.segments] == [1, 2]
    assert transcript.segments[0].text == "Olá & ç\nlinha 2"
    assert transcript.segments[1].start == transcript.segments[1].end


@pytest.mark.parametrize(
    ("parser", "content"),
    [
        (parse_vtt, "not vtt"),
        (parse_vtt, "WEBVTT\n\n00:61:00.000 --> 00:62:00.000\nx"),
        (parse_vtt, "WEBVTT\n\n00:00:02.000 --> 00:00:01.000\nx"),
        (parse_srt, "x\n00:00:00,000 --> 00:00:01,000\ntext"),
        (parse_srt, "1\n00:00:00.000 --> 00:00:01.000\ntext"),
    ],
)
def test_parsers_reject_corrupt_source(parser: object, content: str) -> None:
    with pytest.raises(TranscriptError) as captured:
        parser(content, **META)  # type: ignore[operator]
    assert captured.value.code is TranscriptErrorCode.PARSE_FAILED


def test_empty_source_is_typed_empty_transcript() -> None:
    with pytest.raises(TranscriptError) as captured:
        parse_vtt("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\n   ", **META)
    assert captured.value.code is TranscriptErrorCode.TRANSCRIPT_EMPTY


def test_out_of_order_source_is_rejected_instead_of_silently_retimed() -> None:
    content = """WEBVTT

00:00:02.000 --> 00:00:03.000
second

00:00:01.000 --> 00:00:02.000
first
"""
    with pytest.raises(TranscriptError) as captured:
        parse_vtt(content, **META)
    assert captured.value.code is TranscriptErrorCode.PARSE_FAILED


def test_txt_is_plain_deterministic_unicode_text_without_timestamps() -> None:
    first = convert_transcript(_transcript(), TranscriptFormat.TXT)
    second = convert_transcript(_transcript(), TranscriptFormat.TXT)
    assert first == second
    assert "-->" not in first and "00:00" not in first
    assert "日本語 👋" in first and "العربية" in first and "cafe\u0301" in first
    assert validate_transcript_content(first, TranscriptFormat.TXT)


def test_markdown_has_safe_metadata_and_required_source() -> None:
    content = convert_transcript(_transcript(), TranscriptFormat.MARKDOWN)
    assert content.startswith("# Título \\*especial\\*")
    assert "- Canal: Canal \\#1" in content
    assert "- Fonte: YouTube" in content
    assert "## Transcrição" in content
    assert validate_transcript_content(content, TranscriptFormat.MARKDOWN)


def test_srt_rounding_multiline_order_and_validation() -> None:
    content = convert_transcript(_transcript(), TranscriptFormat.SRT)
    assert "00:00:00,000 --> 00:00:01,235" in content
    assert "00:00:01,235 --> 00:01:02,005" in content
    assert "Olá & mundo\n日本語 👋" in content
    assert validate_transcript_content(content, TranscriptFormat.SRT)
    assert not validate_transcript_content(content.replace("\n2\n", "\n4\n"), TranscriptFormat.SRT)


def test_vtt_is_real_webvtt_and_validates_header() -> None:
    content = convert_transcript(_transcript(), TranscriptFormat.VTT)
    assert content.startswith("WEBVTT\n\n1\n00:00:00.000 --> 00:00:01.235")
    assert validate_transcript_content(content, TranscriptFormat.VTT)
    assert not validate_transcript_content(content.removeprefix("WEBVTT\n"), TranscriptFormat.VTT)


def test_json_has_versioned_unambiguous_schema_and_round_trips() -> None:
    content = convert_transcript(_transcript(), TranscriptFormat.JSON)
    document = json.loads(content)
    assert document["schema_version"] == TRANSCRIPT_SCHEMA_VERSION
    assert document["time_unit"] == "milliseconds"
    assert document["video"]["id"] == "dQw4w9WgXcQ"
    assert document["source"] == {"format": "vtt", "provider": "youtube"}
    assert document["language"]["code"] == "pt-BR"
    assert document["track_type"] == "manual"
    assert document["segments"][0]["end"] == 1235
    assert document["segments"][0]["text"].endswith("日本語 👋")
    assert validate_transcript_content(content, TranscriptFormat.JSON)
    assert content == convert_transcript(_transcript(), TranscriptFormat.JSON)


@pytest.mark.parametrize("format", list(TranscriptFormat))
def test_all_formats_reject_empty_or_bom_content(format: TranscriptFormat) -> None:
    assert not validate_transcript_content("", format)
    assert not validate_transcript_content("\ufeffcontent", format)


def test_json_validator_rejects_wrong_schema_and_invalid_temporal_data() -> None:
    document = json.loads(convert_transcript(_transcript(), TranscriptFormat.JSON))
    document["schema_version"] = "future"
    assert not validate_transcript_content(json.dumps(document), TranscriptFormat.JSON)
    document["schema_version"] = TRANSCRIPT_SCHEMA_VERSION
    document["segments"][0]["end"] = -1
    assert not validate_transcript_content(json.dumps(document), TranscriptFormat.JSON)


def test_all_five_formats_preserve_multiscript_unicode_without_bom() -> None:
    text = "Português: ação e ç; 한국어; 中文; 🧑🏽‍💻; cafe\u0301"
    transcript = Transcript(
        **META,
        segments=(TranscriptSegment(1, 0, 1, text),),
        source_format="vtt",
    )

    for output_format in TranscriptFormat:
        content = convert_transcript(transcript, output_format)
        assert not content.startswith("\ufeff")
        assert text in content
        assert content.encode("utf-8").decode("utf-8") == content
        assert validate_transcript_content(content, output_format)

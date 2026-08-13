"""Deterministic, side-effect-free transcript parsing and conversion."""

from __future__ import annotations

import json
import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from html.parser import HTMLParser
from typing import Any, Final

from noxflow.domain.errors import ValidationError
from noxflow.domain.transcript import (
    TRANSCRIPT_SCHEMA_VERSION,
    TrackType,
    Transcript,
    TranscriptError,
    TranscriptErrorCode,
    TranscriptFormat,
    TranscriptSegment,
)

_TIMESTAMP = re.compile(
    r"^(?:(?P<hours>\d+):)?(?P<minutes>\d{2}):(?P<seconds>\d{2})"
    r"(?P<separator>[.,])(?P<milliseconds>\d{3})$"
)
_TIMING_LINE = re.compile(r"^(?P<start>\S+)\s+-->\s+(?P<end>\S+)(?:\s+.*)?$")
_SRT_TIMING_LINE = re.compile(r"^(?P<start>\S+)\s+-->\s+(?P<end>\S+)\s*$")
_VTT_HEADER: Final = "WEBVTT"


class _TextExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []

    def handle_data(self, data: str) -> None:
        self.parts.append(data)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if tag.casefold() == "br":
            self.parts.append("\n")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.handle_starttag(tag, attrs)

    def get_text(self) -> str:
        return "".join(self.parts)


def parse_vtt(
    content: str,
    *,
    video_id: str,
    title: str,
    language_code: str,
    language_name: str,
    track_type: TrackType,
    url: str | None = None,
    channel: str | None = None,
) -> Transcript:
    lines = _normalized_lines(content)
    header = lines[0].lstrip("\ufeff") if lines else ""
    if header != _VTT_HEADER and not header.startswith((f"{_VTT_HEADER} ", f"{_VTT_HEADER}\t")):
        raise _parse_error("Cabeçalho WebVTT ausente.")
    blocks = _blocks(lines[1:])
    raw_segments: list[tuple[float, float, str]] = []
    for block in blocks:
        if not block or _is_vtt_metadata_block(block):
            continue
        timing_index = 0 if "-->" in block[0] else 1
        if timing_index >= len(block):
            raise _parse_error("Cue WebVTT sem timestamps.")
        match = _TIMING_LINE.fullmatch(block[timing_index])
        if match is None:
            raise _parse_error("Timestamp WebVTT inválido.")
        text = _clean_cue_text("\n".join(block[timing_index + 1 :]))
        if not text:
            continue
        raw_segments.append(
            (_parse_timestamp(match["start"], "."), _parse_timestamp(match["end"], "."), text)
        )
    return _build_transcript(
        raw_segments,
        video_id=video_id,
        title=title,
        url=url,
        channel=channel,
        language_code=language_code,
        language_name=language_name,
        track_type=track_type,
        source_format="vtt",
    )


def parse_srt(
    content: str,
    *,
    video_id: str,
    title: str,
    language_code: str,
    language_name: str,
    track_type: TrackType,
    url: str | None = None,
    channel: str | None = None,
) -> Transcript:
    blocks = _blocks(_normalized_lines(content))
    raw_segments: list[tuple[float, float, str]] = []
    for block in blocks:
        if len(block) < 2 or not block[0].lstrip("\ufeff").isdigit():
            raise _parse_error("Cue SRT sem sequência numérica.")
        match = _SRT_TIMING_LINE.fullmatch(block[1])
        if match is None:
            raise _parse_error("Timestamp SRT inválido.")
        text = _clean_cue_text("\n".join(block[2:]))
        if not text:
            continue
        raw_segments.append(
            (_parse_timestamp(match["start"], ","), _parse_timestamp(match["end"], ","), text)
        )
    return _build_transcript(
        raw_segments,
        video_id=video_id,
        title=title,
        url=url,
        channel=channel,
        language_code=language_code,
        language_name=language_name,
        track_type=track_type,
        source_format="srt",
    )


def convert_transcript(transcript: Transcript, format: TranscriptFormat) -> str:
    if not isinstance(transcript, Transcript) or not isinstance(format, TranscriptFormat):
        raise TranscriptError(
            TranscriptErrorCode.CONVERSION_FAILED,
            "Formato de transcrição não suportado.",
        )
    converters = {
        TranscriptFormat.TXT: _to_txt,
        TranscriptFormat.MARKDOWN: _to_markdown,
        TranscriptFormat.SRT: _to_srt,
        TranscriptFormat.VTT: _to_vtt,
        TranscriptFormat.JSON: _to_json,
    }
    try:
        return converters[format](transcript)
    except TranscriptError:
        raise
    except (TypeError, ValueError) as exc:
        raise TranscriptError(
            TranscriptErrorCode.CONVERSION_FAILED,
            "Não foi possível converter a transcrição.",
            technical_detail=str(exc),
        ) from exc


def validate_transcript_content(content: str, format: TranscriptFormat) -> bool:
    if not isinstance(content, str) or content.startswith("\ufeff") or not content.strip():
        return False
    try:
        if format is TranscriptFormat.TXT:
            return bool(content.strip())
        if format is TranscriptFormat.MARKDOWN:
            return (
                content.startswith("# ")
                and "\n- ID: `" in content
                and "\n- Idioma: " in content
                and "\n- Tipo: " in content
                and "\n- Fonte: YouTube\n" in content
                and "\n## Transcrição\n\n" in content
                and bool(content.rsplit("\n## Transcrição\n\n", 1)[-1].strip())
            )
        if format is TranscriptFormat.SRT:
            return _validate_timed_output(content, srt=True)
        if format is TranscriptFormat.VTT:
            return _validate_timed_output(content, srt=False)
        if format is TranscriptFormat.JSON:
            return _validate_json(content)
    except (
        ArithmeticError,
        AttributeError,
        KeyError,
        TypeError,
        ValueError,
        json.JSONDecodeError,
        ValidationError,
        TranscriptError,
    ):
        return False
    return False


def _to_txt(transcript: Transcript) -> str:
    return "\n".join(segment.text for segment in transcript.segments) + "\n"


def _to_markdown(transcript: Transcript) -> str:
    metadata = [
        f"# {_escape_markdown(transcript.title)}",
        "",
        f"- Canal: {_escape_markdown(transcript.channel or 'Não informado')}",
        f"- URL: {_escape_markdown(transcript.url or 'Não informada')}",
        f"- ID: `{transcript.video_id}`",
        (f"- Idioma: {_escape_markdown(transcript.language_name)} (`{transcript.language_code}`)"),
        f"- Tipo: {'Manual' if transcript.track_type is TrackType.MANUAL else 'Automática'}",
        "- Fonte: YouTube",
        "",
        "## Transcrição",
        "",
    ]
    body = "\n\n".join(_escape_markdown(segment.text) for segment in transcript.segments)
    return "\n".join(metadata) + "\n" + body + "\n"


def _to_srt(transcript: Transcript) -> str:
    cues = [
        f"{segment.sequence}\n{_format_time(segment.start, srt=True)} --> "
        f"{_format_time(segment.end, srt=True)}\n{segment.text}"
        for segment in transcript.segments
    ]
    return "\n\n".join(cues) + "\n"


def _to_vtt(transcript: Transcript) -> str:
    cues = [
        f"{segment.sequence}\n{_format_time(segment.start, srt=False)} --> "
        f"{_format_time(segment.end, srt=False)}\n{segment.text}"
        for segment in transcript.segments
    ]
    return "WEBVTT\n\n" + "\n\n".join(cues) + "\n"


def _to_json(transcript: Transcript) -> str:
    document = {
        "language": {"code": transcript.language_code, "name": transcript.language_name},
        "schema_version": TRANSCRIPT_SCHEMA_VERSION,
        "segments": [
            {
                "end": _milliseconds(segment.end),
                "sequence": segment.sequence,
                "start": _milliseconds(segment.start),
                "text": segment.text,
            }
            for segment in transcript.segments
        ],
        "source": {"format": transcript.source_format, "provider": "youtube"},
        "time_unit": "milliseconds",
        "track_type": transcript.track_type.value,
        "video": {
            "channel": transcript.channel,
            "id": transcript.video_id,
            "title": transcript.title,
            "url": transcript.url,
        },
    }
    return json.dumps(document, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _validate_timed_output(content: str, *, srt: bool) -> bool:
    lines = _normalized_lines(content)
    if not srt:
        if not lines or lines[0] != "WEBVTT":
            return False
        lines = lines[1:]
    blocks = _blocks(lines)
    if not blocks:
        return False
    previous_start = -1.0
    for expected, block in enumerate(blocks, start=1):
        if len(block) < 3 or block[0] != str(expected) or not "\n".join(block[2:]).strip():
            return False
        match = (_SRT_TIMING_LINE if srt else _TIMING_LINE).fullmatch(block[1])
        if match is None:
            return False
        separator = "," if srt else "."
        start = _parse_timestamp(match["start"], separator)
        end = _parse_timestamp(match["end"], separator)
        if start < previous_start or end < start:
            return False
        previous_start = start
    return True


def _validate_json(content: str) -> bool:
    raw = json.loads(content)
    if not isinstance(raw, dict):
        return False
    if raw.get("schema_version") != TRANSCRIPT_SCHEMA_VERSION:
        return False
    if raw.get("time_unit") != "milliseconds":
        return False
    video = raw.get("video")
    source = raw.get("source")
    language = raw.get("language")
    segments = raw.get("segments")
    if (
        not isinstance(video, dict)
        or not isinstance(source, dict)
        or not isinstance(language, dict)
    ):
        return False
    if source.get("provider") != "youtube" or not isinstance(segments, list) or not segments:
        return False
    if not all(_valid_json_segment(item) for item in segments):
        return False
    track_type = TrackType(raw["track_type"])
    converted_segments = tuple(
        TranscriptSegment(
            sequence=item["sequence"],
            start=item["start"] / 1000,
            end=item["end"] / 1000,
            text=item["text"],
        )
        for item in segments
    )
    Transcript(
        video_id=video["id"],
        title=video["title"],
        url=video.get("url"),
        channel=video.get("channel"),
        language_code=language["code"],
        language_name=language["name"],
        track_type=track_type,
        segments=converted_segments,
        source_format=source["format"],
    )
    return True


def _build_transcript(
    raw_segments: list[tuple[float, float, str]],
    **metadata: Any,
) -> Transcript:
    if not raw_segments:
        raise TranscriptError(
            TranscriptErrorCode.TRANSCRIPT_EMPTY,
            "A transcrição não possui conteúdo textual útil.",
        )
    try:
        segments = tuple(
            TranscriptSegment(sequence=index, start=start, end=end, text=text)
            for index, (start, end, text) in enumerate(raw_segments, start=1)
        )
        return Transcript(segments=segments, **metadata)
    except ValidationError as exc:
        raise _parse_error(str(exc)) from exc


def _parse_timestamp(value: str, required_separator: str) -> float:
    match = _TIMESTAMP.fullmatch(value)
    if match is None or match["separator"] != required_separator:
        raise _parse_error("Timestamp de legenda inválido.")
    if required_separator == "," and match["hours"] is None:
        raise _parse_error("Timestamp SRT sem horas.")
    hours = int(match["hours"] or 0)
    minutes = int(match["minutes"])
    seconds = int(match["seconds"])
    if minutes >= 60 or seconds >= 60:
        raise _parse_error("Timestamp de legenda fora do intervalo.")
    return hours * 3600 + minutes * 60 + seconds + int(match["milliseconds"]) / 1000


def _format_time(value: float, *, srt: bool) -> str:
    total = _milliseconds(value)
    hours, remainder = divmod(total, 3_600_000)
    minutes, remainder = divmod(remainder, 60_000)
    seconds, milliseconds = divmod(remainder, 1_000)
    separator = "," if srt else "."
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}{separator}{milliseconds:03d}"


def _milliseconds(value: float) -> int:
    try:
        return int((Decimal(str(value)) * 1000).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except InvalidOperation as exc:
        raise ValueError("timestamp inválido") from exc


def _clean_cue_text(value: str) -> str:
    extractor = _TextExtractor()
    extractor.feed(value)
    extractor.close()
    return extractor.get_text()


def _escape_markdown(value: str) -> str:
    value = value.replace("\r\n", "\n").replace("\r", "\n")
    value = value.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    return re.sub(r"([\\`*_{}\[\]()#+.!|>\-])", r"\\\1", value).replace("\n", "  \n")


def _is_vtt_metadata_block(block: list[str]) -> bool:
    first_line = block[0]
    if any(
        first_line == marker or first_line.startswith((f"{marker} ", f"{marker}\t"))
        for marker in ("NOTE", "STYLE", "REGION")
    ):
        return True
    return all(line.startswith(("Kind:", "Language:")) for line in block)


def _valid_json_segment(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    sequence = value.get("sequence")
    start = value.get("start")
    end = value.get("end")
    text = value.get("text")
    return (
        isinstance(sequence, int)
        and not isinstance(sequence, bool)
        and isinstance(start, int)
        and not isinstance(start, bool)
        and isinstance(end, int)
        and not isinstance(end, bool)
        and isinstance(text, str)
    )


def _normalized_lines(content: str) -> list[str]:
    if not isinstance(content, str):
        raise _parse_error("Conteúdo de legenda inválido.")
    return content.replace("\r\n", "\n").replace("\r", "\n").split("\n")


def _blocks(lines: list[str]) -> list[list[str]]:
    blocks: list[list[str]] = []
    current: list[str] = []
    for line in lines:
        if line.strip():
            current.append(line)
        elif current:
            blocks.append(current)
            current = []
    if current:
        blocks.append(current)
    return blocks


def _parse_error(detail: str) -> TranscriptError:
    return TranscriptError(
        TranscriptErrorCode.PARSE_FAILED,
        "Não foi possível interpretar a legenda-fonte.",
        technical_detail=detail,
    )

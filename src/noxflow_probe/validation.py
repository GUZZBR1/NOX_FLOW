from __future__ import annotations

import json
import shutil
import subprocess
from collections.abc import Mapping
from pathlib import Path
from typing import cast

from noxflow_probe.media_probe import build_ffprobe_args
from noxflow_probe.models import JsonValue, ValidationResult


def validate_file(path: Path, media_type: str, *, expect_audio: bool = True) -> ValidationResult:
    if media_type == "subtitle":
        return validate_subtitle(path)
    return validate_media(path, media_type, expect_audio=expect_audio)


def validate_subtitle(path: Path) -> ValidationResult:
    checks = {"exists": path.is_file(), "non_empty": False, "utf8": False, "structured": False}
    errors: list[str] = []
    if not checks["exists"]:
        errors.append("arquivo inexistente")
    else:
        checks["non_empty"] = path.stat().st_size > 0
        try:
            text = path.read_text(encoding="utf-8")
            checks["utf8"] = True
            suffix = path.suffix.lower()
            checks["structured"] = (
                (suffix == ".vtt" and text.lstrip("\ufeff").startswith("WEBVTT"))
                or (suffix == ".srt" and "-->" in text)
                or (suffix in {".json3", ".json"} and _valid_json(text))
                or (suffix not in {".vtt", ".srt", ".json3", ".json"} and bool(text.strip()))
            )
        except UnicodeDecodeError:
            errors.append("arquivo nao e UTF-8 valido")
    for name, passed in checks.items():
        if not passed and name not in {"exists", "utf8"}:
            errors.append(f"verificacao falhou: {name}")
    return ValidationResult(
        all(checks.values()), "subtitle", str(path), checks, errors=tuple(errors)
    )


def validate_media(
    path: Path,
    media_type: str,
    *,
    expect_audio: bool = True,
    expected_max_height: int | None = None,
    expected_bitrate_kbps: int | None = None,
) -> ValidationResult:
    checks = {
        "exists": path.is_file(),
        "non_empty": path.is_file() and path.stat().st_size > 0,
        "container_readable": False,
        "duration_valid": False,
        "has_video": False,
        "has_audio": False,
        "codec_expected": False,
        "resolution_coherent": False,
        "bitrate_coherent": False,
        "metadata_present": False,
    }
    errors: list[str] = []
    ffprobe = shutil.which("ffprobe")
    if not checks["exists"] or ffprobe is None:
        if not checks["exists"]:
            errors.append("arquivo inexistente")
        if ffprobe is None:
            errors.append("ffprobe nao encontrado")
        return ValidationResult(False, media_type, str(path), checks, errors=tuple(errors))
    completed = subprocess.run(
        build_ffprobe_args(ffprobe, path),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
        check=False,
    )
    if completed.returncode != 0:
        errors.append("ffprobe nao conseguiu ler o arquivo")
        return ValidationResult(False, media_type, str(path), checks, errors=tuple(errors))
    try:
        payload = cast(dict[str, object], json.loads(completed.stdout))
    except json.JSONDecodeError:
        errors.append("ffprobe retornou JSON invalido")
        return ValidationResult(False, media_type, str(path), checks, errors=tuple(errors))
    streams_raw = payload.get("streams")
    streams = streams_raw if isinstance(streams_raw, list) else []
    video_streams = [
        item for item in streams if isinstance(item, Mapping) and item.get("codec_type") == "video"
    ]
    audio_streams = [
        item for item in streams if isinstance(item, Mapping) and item.get("codec_type") == "audio"
    ]
    fmt = payload.get("format")
    duration = fmt.get("duration") if isinstance(fmt, Mapping) else None
    checks["container_readable"] = True
    checks["duration_valid"] = _positive_number(duration)
    checks["has_video"] = bool(video_streams)
    checks["has_audio"] = bool(audio_streams)
    checks["codec_expected"] = media_type != "mp3" or any(
        stream.get("codec_name") == "mp3" for stream in audio_streams
    )
    heights = [
        stream.get("height") for stream in video_streams if isinstance(stream.get("height"), int)
    ]
    checks["resolution_coherent"] = expected_max_height is None or all(
        cast(int, height) <= expected_max_height for height in heights
    )
    observed_bitrate = _observed_bitrate(audio_streams, fmt)
    checks["bitrate_coherent"] = expected_bitrate_kbps is None or (
        observed_bitrate is not None
        and abs(observed_bitrate / 1000 - expected_bitrate_kbps) <= expected_bitrate_kbps * 0.2
    )
    tags = fmt.get("tags") if isinstance(fmt, Mapping) else None
    checks["metadata_present"] = expected_bitrate_kbps is None or (
        isinstance(tags, Mapping) and bool(tags.get("title")) and bool(tags.get("artist"))
    )
    required = ["exists", "non_empty", "container_readable", "duration_valid"]
    if media_type == "video":
        required.append("has_video")
        required.append("resolution_coherent")
        if expect_audio:
            required.append("has_audio")
    elif media_type == "mp3":
        required.extend(("has_audio", "codec_expected", "bitrate_coherent", "metadata_present"))
        if video_streams and not all(_is_attached_picture(stream) for stream in video_streams):
            errors.append("MP3 contem fluxo de video que nao e capa incorporada")
    valid = all(checks[name] for name in required) and not errors
    details: dict[str, JsonValue] = {
        "format": _json_mapping(fmt),
        "video_streams": [_json_mapping(item) for item in video_streams],
        "audio_streams": [_json_mapping(item) for item in audio_streams],
        "observed_audio_bitrate": observed_bitrate,
    }
    return ValidationResult(valid, media_type, str(path), checks, details, tuple(errors))


def _positive_number(value: object) -> bool:
    try:
        return float(str(value)) > 0
    except (TypeError, ValueError):
        return False


def _is_attached_picture(stream: Mapping[object, object]) -> bool:
    disposition = stream.get("disposition")
    return isinstance(disposition, Mapping) and disposition.get("attached_pic") == 1


def _valid_json(text: str) -> bool:
    try:
        json.loads(text)
    except json.JSONDecodeError:
        return False
    return True


def _json_mapping(value: object) -> dict[str, JsonValue]:
    if not isinstance(value, Mapping):
        return {}
    result: dict[str, JsonValue] = {}
    for key, item in value.items():
        converted = _json_value(item)
        if converted is not None or item is None:
            result[str(key)] = converted
    return result


def _json_value(value: object) -> JsonValue:
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    return str(value)


def _observed_bitrate(audio_streams: list[Mapping[object, object]], fmt: object) -> float | None:
    values = [stream.get("bit_rate") for stream in audio_streams]
    if isinstance(fmt, Mapping):
        values.append(fmt.get("bit_rate"))
    for value in values:
        try:
            bitrate = float(str(value))
        except (TypeError, ValueError):
            continue
        if bitrate > 0:
            return bitrate
    return None

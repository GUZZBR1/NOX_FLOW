"""Safe FFmpeg processing and typed ffprobe normalization for M5 staging media."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any, BinaryIO

from noxflow.domain.media import MediaError, MediaErrorCode, MediaMetadata
from noxflow.domain.sanitization import sanitize_technical_text
from noxflow.ports.media_processing import (
    MediaExpectation,
    MediaInspection,
    MediaKind,
    MediaProbe,
    MediaProcessingRequest,
    MediaStream,
    MediaStreamKind,
    ProcessingResult,
    ThumbnailFailurePolicy,
    ToolPreflight,
)

_MAX_STDOUT_BYTES = 8 * 1024 * 1024
_MAX_STDERR_BYTES = 16 * 1024
_VERSION_TIMEOUT_SECONDS = 5.0
_FORCE_KILL_SIGNAL = int(getattr(signal, "SIGKILL", 9))
_DURATION_TOLERANCE_SECONDS = 3.0
_DURATION_TOLERANCE_RATIO = 0.05
_BITRATE_TOLERANCE_RATIO = 0.20
_TERMINATE_GRACE_SECONDS = 2.0


_VERSION_LOCK = threading.Lock()
_VERSION_CACHE: dict[tuple[str, str], str] = {}


class FFmpegMediaProcessor:
    """Processes only staging paths; publication remains a filesystem responsibility."""

    def __init__(
        self,
        *,
        ffmpeg_command: str = "ffmpeg",
        ffprobe_command: str = "ffprobe",
        processing_timeout_seconds: float = 6 * 60 * 60,
        probe_timeout_seconds: float = 30.0,
    ) -> None:
        if processing_timeout_seconds <= 0 or probe_timeout_seconds <= 0:
            raise ValueError("timeouts devem ser positivos")
        self._ffmpeg_command = ffmpeg_command
        self._ffprobe_command = ffprobe_command
        self._processing_timeout = processing_timeout_seconds
        self._probe_timeout = probe_timeout_seconds
        self._cancelled = threading.Event()
        self._lock = threading.Lock()
        self._process: subprocess.Popen[bytes] | None = None

    def preflight(
        self,
        *,
        require_ffmpeg: bool = True,
        require_ffprobe: bool = True,
    ) -> ToolPreflight:
        ffmpeg_path = self._resolve_tool(self._ffmpeg_command) if require_ffmpeg else None
        ffprobe_path = self._resolve_tool(self._ffprobe_command) if require_ffprobe else None
        ffmpeg_version = (
            self._tool_version(ffmpeg_path, "ffmpeg", MediaErrorCode.FFMPEG_FAILED)
            if ffmpeg_path is not None
            else None
        )
        ffprobe_version = (
            self._tool_version(ffprobe_path, "ffprobe", MediaErrorCode.FFPROBE_FAILED)
            if ffprobe_path is not None
            else None
        )
        if require_ffmpeg and ffmpeg_path is None:
            raise MediaError(
                MediaErrorCode.FFMPEG_UNAVAILABLE,
                "O FFmpeg não está disponível. Instale-o e confirme que está no PATH.",
            )
        if require_ffprobe and ffprobe_path is None:
            raise MediaError(
                MediaErrorCode.FFPROBE_UNAVAILABLE,
                "O ffprobe não está disponível. Instale-o e confirme que está no PATH.",
            )
        return ToolPreflight(ffmpeg_path, ffprobe_path, ffmpeg_version, ffprobe_version)

    def process(self, request: MediaProcessingRequest) -> ProcessingResult:
        self._ensure_ready()
        tools = self.preflight(require_ffmpeg=True, require_ffprobe=False)
        assert tools.ffmpeg_path is not None
        self._validate_input(request.input_path)
        if request.audio_input_path is not None:
            self._validate_input(request.audio_input_path)
        request.output_path.parent.mkdir(parents=True, exist_ok=True)
        if request.kind is MediaKind.VIDEO:
            args = self._video_args(tools.ffmpeg_path, request)
            self._run(args, timeout=self._processing_timeout, error_code=self._video_error(request))
            return ProcessingResult(request.output_path)
        return self._process_mp3(tools.ffmpeg_path, request)

    def verify(self, path: Path, expectation: MediaExpectation) -> MediaInspection:
        self._ensure_ready()
        if not path.is_file():
            return MediaInspection(False, path, None, ("arquivo inexistente",))
        try:
            size_bytes = path.stat().st_size
        except OSError as exc:
            raise MediaError(
                MediaErrorCode.MEDIA_INVALID,
                "Não foi possível inspecionar o arquivo de mídia.",
                technical_detail=sanitize_technical_text(str(exc)),
            ) from exc
        if size_bytes < expectation.minimum_size_bytes:
            return MediaInspection(False, path, None, ("arquivo vazio ou pequeno demais",))
        tools = self.preflight(require_ffmpeg=False, require_ffprobe=True)
        assert tools.ffprobe_path is not None
        args = [
            str(tools.ffprobe_path),
            "-v",
            "error",
            "-show_format",
            "-show_streams",
            "-of",
            "json",
            str(path),
        ]
        stdout = self._run(
            args,
            timeout=self._probe_timeout,
            error_code=MediaErrorCode.FFPROBE_FAILED,
            capture_stdout=True,
        )
        probe = _normalize_probe(stdout, size_bytes)
        failures, warnings = _verify_probe(probe, expectation)
        return MediaInspection(not failures, path, probe, tuple(failures), tuple(warnings))

    def cancel(self) -> None:
        self._cancelled.set()
        with self._lock:
            process = self._process
        if process is not None and process.poll() is None:
            _terminate_and_reap(process)

    def reset(self) -> None:
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                raise MediaError(
                    MediaErrorCode.FFMPEG_FAILED,
                    "Ainda existe um processamento de mídia em andamento.",
                )
        self._cancelled.clear()

    def _ensure_ready(self) -> None:
        if self._cancelled.is_set():
            raise MediaError(MediaErrorCode.CANCELLED, "O processamento foi cancelado.")
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                raise MediaError(
                    MediaErrorCode.FFMPEG_FAILED,
                    "Já existe um processamento de mídia em andamento.",
                )

    def _resolve_tool(self, command: str) -> Path | None:
        location = shutil.which(command)
        return Path(location) if location is not None else None

    def _tool_version(self, path: Path, name: str, code: MediaErrorCode) -> str:
        key = (str(path), name)
        with _VERSION_LOCK:
            cached = _VERSION_CACHE.get(key)
        if cached is not None:
            return cached
        stdout = self._run(
            [str(path), "-version"],
            timeout=_VERSION_TIMEOUT_SECONDS,
            error_code=code,
            capture_stdout=True,
        )
        first_line = stdout.decode("utf-8", errors="replace").splitlines()
        version = sanitize_technical_text(first_line[0].strip()) if first_line else ""
        if not version.lower().startswith(f"{name} version "):
            raise MediaError(
                code,
                f"A instalação de {name} respondeu de forma incompatível.",
                technical_detail="saída de versão não reconhecida",
            )
        with _VERSION_LOCK:
            _VERSION_CACHE[key] = version
        return version

    def _process_mp3(self, ffmpeg_path: Path, request: MediaProcessingRequest) -> ProcessingResult:
        assert request.mp3_profile is not None
        use_thumbnail = request.mp3_profile.embed_thumbnail and request.thumbnail_path is not None
        if use_thumbnail:
            assert request.thumbnail_path is not None
            try:
                self._validate_input(request.thumbnail_path)
                self._run(
                    self._mp3_args(ffmpeg_path, request, include_thumbnail=True),
                    timeout=self._processing_timeout,
                    error_code=MediaErrorCode.THUMBNAIL_FAILED,
                )
                return ProcessingResult(request.output_path, thumbnail_embedded=True)
            except MediaError as exc:
                if request.thumbnail_failure_policy is ThumbnailFailurePolicy.FAIL or exc.code in {
                    MediaErrorCode.CANCELLED,
                    MediaErrorCode.TIMEOUT,
                }:
                    raise
                with suppress(OSError):
                    request.output_path.unlink()
                self._run(
                    self._mp3_args(ffmpeg_path, request, include_thumbnail=False),
                    timeout=self._processing_timeout,
                    error_code=MediaErrorCode.FFMPEG_FAILED,
                )
                return ProcessingResult(
                    request.output_path,
                    ("O MP3 foi criado sem capa porque a miniatura não pôde ser incorporada.",),
                )
        self._run(
            self._mp3_args(ffmpeg_path, request, include_thumbnail=False),
            timeout=self._processing_timeout,
            error_code=MediaErrorCode.FFMPEG_FAILED,
        )
        warnings = (
            ("O MP3 foi criado sem capa porque nenhuma miniatura estava disponível.",)
            if request.mp3_profile.embed_thumbnail
            else ()
        )
        return ProcessingResult(request.output_path, warnings)

    def _video_args(self, ffmpeg_path: Path, request: MediaProcessingRequest) -> list[str]:
        assert request.video_plan is not None
        args = _base_ffmpeg_args(ffmpeg_path)
        args.extend(("-i", str(request.input_path)))
        if request.audio_input_path is not None:
            args.extend(("-i", str(request.audio_input_path), "-map", "0:v:0", "-map", "1:a:0"))
        else:
            args.extend(("-map", "0:v:0", "-map", "0:a?"))
        if request.video_plan.needs_video_transcode:
            if request.video_plan.output_container == "mp4":
                args.extend(
                    (
                        "-c:v",
                        "libx264",
                        "-preset",
                        "medium",
                        "-crf",
                        "20",
                        "-c:a",
                        "aac",
                        "-b:a",
                        "192k",
                    )
                )
            elif request.video_plan.output_container == "webm":
                args.extend(("-c:v", "libvpx-vp9", "-crf", "30", "-b:v", "0"))
                args.extend(("-c:a", "libopus", "-b:a", "160k"))
            else:
                args.extend(("-c:v", "libx264", "-preset", "medium", "-crf", "20"))
                args.extend(("-c:a", "copy"))
        elif request.video_plan.needs_audio_transcode:
            args.extend(("-c:v", "copy", "-c:a", "aac", "-b:a", "192k"))
        else:
            args.extend(("-c", "copy"))
        args.extend(("-map_metadata", "-1", str(request.output_path)))
        return args

    def _mp3_args(
        self,
        ffmpeg_path: Path,
        request: MediaProcessingRequest,
        *,
        include_thumbnail: bool,
    ) -> list[str]:
        assert request.mp3_profile is not None
        assert request.metadata is not None
        args = _base_ffmpeg_args(ffmpeg_path)
        args.extend(("-i", str(request.input_path)))
        if include_thumbnail:
            assert request.thumbnail_path is not None
            args.extend(("-i", str(request.thumbnail_path), "-map", "0:a:0", "-map", "1:v:0"))
        else:
            args.extend(("-map", "0:a:0"))
        if not include_thumbnail:
            args.append("-vn")
        args.extend(
            (
                "-map_metadata",
                "-1",
                "-c:a",
                "libmp3lame",
                "-b:a",
                f"{int(request.mp3_profile.bitrate)}k",
                "-id3v2_version",
                "3",
            )
        )
        if include_thumbnail:
            args.extend(
                (
                    "-c:v",
                    "mjpeg",
                    "-disposition:v:0",
                    "attached_pic",
                    "-metadata:s:v",
                    "title=Album cover",
                    "-metadata:s:v",
                    "comment=Cover (front)",
                )
            )
        if request.mp3_profile.embed_metadata:
            for key, value in _metadata_pairs(request.metadata):
                args.extend(("-metadata", f"{key}={value}"))
        args.append(str(request.output_path))
        return args

    def _run(
        self,
        args: Sequence[str],
        *,
        timeout: float,
        error_code: MediaErrorCode,
        capture_stdout: bool = False,
    ) -> bytes:
        process: subprocess.Popen[bytes] | None = None
        stdout = bytearray()
        stderr = bytearray()
        stdout_exceeded = threading.Event()
        readers: list[threading.Thread] = []
        try:
            process = subprocess.Popen(
                list(args),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE if capture_stdout else subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                shell=False,
                start_new_session=os.name == "posix",
                creationflags=0x00000200 if os.name == "nt" else 0,
            )
            with self._lock:
                self._process = process
            if self._cancelled.is_set():
                _terminate_and_reap(process)
                raise MediaError(MediaErrorCode.CANCELLED, "O processamento foi cancelado.")
            if process.stdout is not None:
                readers.append(
                    threading.Thread(
                        target=_drain_bounded,
                        args=(process.stdout, stdout, _MAX_STDOUT_BYTES, stdout_exceeded),
                        daemon=True,
                        name="noxflow-ffprobe-stdout",
                    )
                )
            assert process.stderr is not None
            readers.append(
                threading.Thread(
                    target=_drain_tail,
                    args=(process.stderr, stderr, _MAX_STDERR_BYTES),
                    daemon=True,
                    name="noxflow-media-stderr",
                )
            )
            for reader in readers:
                reader.start()
            deadline = time.monotonic() + timeout
            while process.poll() is None:
                if self._cancelled.is_set():
                    _terminate_and_reap(process)
                    raise MediaError(MediaErrorCode.CANCELLED, "O processamento foi cancelado.")
                if stdout_exceeded.is_set():
                    _terminate_and_reap(process)
                    raise MediaError(
                        error_code, "A resposta da ferramenta excedeu o limite de segurança."
                    )
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    _terminate_and_reap(process)
                    raise MediaError(
                        MediaErrorCode.TIMEOUT, "O processamento excedeu o tempo limite."
                    )
                with suppress(subprocess.TimeoutExpired):
                    process.wait(timeout=min(0.1, remaining))
            for reader in readers:
                reader.join(timeout=2.0)
            if any(reader.is_alive() for reader in readers):
                _terminate_and_reap(process)
                raise MediaError(error_code, "A ferramenta de mídia não encerrou corretamente.")
        except OSError as exc:
            raise MediaError(
                error_code,
                "Não foi possível iniciar a ferramenta de mídia.",
                technical_detail=sanitize_technical_text(str(exc)),
            ) from exc
        finally:
            if process is not None and any(reader.is_alive() for reader in readers):
                if process.poll() is None:
                    _terminate_and_reap(process)
                for reader in readers:
                    reader.join(timeout=2.0)
            with self._lock:
                self._process = None
        if self._cancelled.is_set():
            raise MediaError(MediaErrorCode.CANCELLED, "O processamento foi cancelado.")
        if stdout_exceeded.is_set():
            raise MediaError(error_code, "A resposta da ferramenta excedeu o limite de segurança.")
        if process.returncode != 0:
            detail = sanitize_technical_text(bytes(stderr).decode("utf-8", errors="replace"))
            raise MediaError(
                error_code,
                _failure_message(error_code),
                technical_detail=detail or f"exit code {process.returncode}",
            )
        return bytes(stdout)

    @staticmethod
    def _validate_input(path: Path) -> None:
        if not path.is_file():
            raise MediaError(MediaErrorCode.MEDIA_INVALID, "Arquivo de entrada inexistente.")

    @staticmethod
    def _video_error(request: MediaProcessingRequest) -> MediaErrorCode:
        assert request.video_plan is not None
        return (
            MediaErrorCode.MERGE_FAILED
            if request.video_plan.needs_merge
            else MediaErrorCode.FFMPEG_FAILED
        )


def _base_ffmpeg_args(path: Path) -> list[str]:
    return [str(path), "-nostdin", "-hide_banner", "-loglevel", "error", "-y"]


def _metadata_pairs(metadata: MediaMetadata) -> tuple[tuple[str, str], ...]:
    pairs: list[tuple[str, str]] = [("title", _safe_metadata(metadata.title, 500))]
    if metadata.channel:
        pairs.append(("artist", _safe_metadata(metadata.channel, 300)))
    if metadata.upload_date:
        pairs.append(("date", metadata.upload_date.isoformat()))
    if metadata.source_url:
        pairs.append(("purl", _safe_metadata(metadata.source_url, 2048)))
    pairs.append(("youtube_video_id", _safe_metadata(metadata.video_id, 200)))
    return tuple(pairs)


def _safe_metadata(value: str, limit: int) -> str:
    return " ".join(value.replace("\x00", "").split())[:limit]


def _normalize_probe(payload_bytes: bytes, file_size: int) -> MediaProbe:
    try:
        payload = json.loads(
            payload_bytes.decode("utf-8", errors="strict"),
            parse_constant=_reject_constant,
        )
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError) as exc:
        raise MediaError(
            MediaErrorCode.FFPROBE_FAILED,
            "O ffprobe retornou uma resposta inválida.",
            technical_detail="JSON inválido",
        ) from exc
    if not isinstance(payload, dict):
        raise _invalid_probe("objeto raiz ausente")
    format_payload = payload.get("format")
    streams_payload = payload.get("streams")
    if not isinstance(format_payload, Mapping) or not isinstance(streams_payload, list):
        raise _invalid_probe("estrutura format/streams ausente")
    duration = _positive_float(format_payload.get("duration"))
    if duration is None:
        durations = [
            value
            for item in streams_payload
            if isinstance(item, Mapping)
            if (value := _positive_float(item.get("duration"))) is not None
        ]
        duration = max(durations, default=None)
    if duration is None:
        raise _invalid_probe("duração positiva ausente")
    names = tuple(
        sorted(
            {
                item.strip().lower()
                for item in str(format_payload.get("format_name") or "").split(",")
                if item.strip()
            }
        )
    )
    if not names:
        raise _invalid_probe("contêiner ausente")
    streams = tuple(
        _normalize_stream(item, position)
        for position, item in enumerate(streams_payload)
        if isinstance(item, Mapping)
    )
    if not streams:
        raise _invalid_probe("streams ausentes")
    tags = _normalize_tags(format_payload.get("tags"))
    return MediaProbe(
        names,
        duration,
        file_size,
        _positive_int(format_payload.get("bit_rate")),
        streams,
        tags,
    )


def _normalize_stream(item: Mapping[Any, Any], position: int) -> MediaStream:
    kind = {
        "video": MediaStreamKind.VIDEO,
        "audio": MediaStreamKind.AUDIO,
    }.get(str(item.get("codec_type") or "").lower(), MediaStreamKind.OTHER)
    disposition = item.get("disposition")
    attached = isinstance(disposition, Mapping) and disposition.get("attached_pic") in {1, "1"}
    index = item.get("index")
    return MediaStream(
        (
            index
            if isinstance(index, int) and not isinstance(index, bool) and index >= 0
            else position
        ),
        kind,
        _optional_text(item.get("codec_name")),
        _positive_float(item.get("duration")),
        _positive_int(item.get("bit_rate")),
        _positive_int(item.get("width")),
        _positive_int(item.get("height")),
        attached,
    )


def _normalize_tags(value: object) -> tuple[tuple[str, str], ...]:
    if not isinstance(value, Mapping):
        return ()
    return tuple(
        sorted(
            (str(key), text)
            for key, item in value.items()
            if (text := _optional_text(item)) is not None
        )
    )


def _verify_probe(probe: MediaProbe, expectation: MediaExpectation) -> tuple[list[str], list[str]]:
    failures: list[str] = []
    warnings: list[str] = []
    video_streams = tuple(
        stream for stream in probe.streams if stream.kind is MediaStreamKind.VIDEO
    )
    audio_streams = tuple(
        stream for stream in probe.streams if stream.kind is MediaStreamKind.AUDIO
    )
    if not _container_matches(expectation.container, probe.format_names):
        failures.append("contêiner final inesperado")
    if expectation.kind is MediaKind.VIDEO and not any(
        not stream.attached_picture for stream in video_streams
    ):
        failures.append("stream de vídeo ausente")
    if expectation.require_audio and not audio_streams:
        failures.append("stream de áudio ausente")
    if expectation.expected_video_codec is not None and not any(
        _codec_matches(expectation.expected_video_codec, stream.codec_name)
        for stream in video_streams
        if not stream.attached_picture
    ):
        failures.append("codec de vídeo inesperado")
    if expectation.expected_audio_codec is not None and not any(
        _codec_matches(expectation.expected_audio_codec, stream.codec_name)
        for stream in audio_streams
    ):
        failures.append("codec de áudio inesperado")
    if expectation.kind is MediaKind.MP3:
        if not any((stream.codec_name or "").casefold() == "mp3" for stream in audio_streams):
            failures.append("codec de áudio não é MP3")
        if any(not stream.attached_picture for stream in video_streams):
            failures.append("MP3 contém stream de vídeo temporal")
        assert expectation.mp3_bitrate is not None
        observed = next(
            (stream.bitrate_bps for stream in audio_streams if stream.bitrate_bps), None
        )
        target = int(expectation.mp3_bitrate) * 1000
        if observed is None or abs(observed - target) > target * _BITRATE_TOLERANCE_RATIO:
            failures.append("bitrate MP3 incompatível com o alvo")
        has_cover = any(stream.attached_picture for stream in video_streams)
        if expectation.expect_thumbnail and not has_cover:
            failures.append("capa incorporada ausente")
        if not expectation.expect_thumbnail and has_cover:
            warnings.append("o MP3 contém uma capa não exigida")
        failures.extend(_metadata_failures(probe, expectation.metadata))
    if expectation.expected_duration_seconds is not None:
        tolerance = max(
            _DURATION_TOLERANCE_SECONDS,
            expectation.expected_duration_seconds * _DURATION_TOLERANCE_RATIO,
        )
        if abs(probe.duration_seconds - expectation.expected_duration_seconds) > tolerance:
            failures.append("duração final diverge significativamente da origem")
    return failures, warnings


def _metadata_failures(probe: MediaProbe, metadata: MediaMetadata | None) -> list[str]:
    if metadata is None:
        return []
    expected = dict(_metadata_pairs(metadata))
    failures: list[str] = []
    for key, value in expected.items():
        observed = probe.tag(key)
        if observed != value:
            failures.append(f"metadado essencial ausente ou divergente: {key}")
    return failures


def _container_matches(expected: str, observed: tuple[str, ...]) -> bool:
    aliases = {
        "mp4": {"mp4", "mov"},
        "m4a": {"mp4", "mov", "m4a"},
        "mkv": {"matroska"},
        "webm": {"webm"},
        "mp3": {"mp3"},
    }
    matches = bool(aliases.get(expected, {expected}).intersection(observed))
    return matches and not (expected == "mkv" and "webm" in observed)


def _codec_matches(expected: str, observed: str | None) -> bool:
    if observed is None:
        return False
    normalized = expected.strip().casefold()
    aliases = {
        "h264": ("h264", "avc", "avc1"),
        "vp9": ("vp9", "vp09"),
        "av1": ("av1", "av01"),
        "mpeg4": ("mpeg4", "mp4v"),
        "aac": ("aac", "mp4a"),
        "opus": ("opus",),
        "mp3": ("mp3",),
    }
    canonical = next(
        (name for name, prefixes in aliases.items() if normalized.startswith(prefixes)), normalized
    )
    return observed.casefold() == canonical


def _positive_float(value: object) -> float | None:
    try:
        result = float(str(value))
    except (TypeError, ValueError, OverflowError):
        return None
    return result if result > 0 and result < float("inf") else None


def _positive_int(value: object) -> int | None:
    try:
        result = int(str(value))
    except (TypeError, ValueError, OverflowError):
        return None
    return result if result > 0 else None


def _optional_text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text or None


def _reject_constant(value: str) -> None:
    raise ValueError(f"constante JSON inválida: {value}")


def _invalid_probe(detail: str) -> MediaError:
    return MediaError(
        MediaErrorCode.FFPROBE_FAILED,
        "O ffprobe retornou uma resposta inválida.",
        technical_detail=detail,
    )


def _failure_message(code: MediaErrorCode) -> str:
    return {
        MediaErrorCode.FFPROBE_FAILED: "O ffprobe não conseguiu validar o arquivo.",
        MediaErrorCode.THUMBNAIL_FAILED: "Não foi possível incorporar a miniatura no MP3.",
        MediaErrorCode.MERGE_FAILED: "O FFmpeg não conseguiu mesclar as streams.",
    }.get(code, "O FFmpeg não conseguiu processar a mídia.")


def _drain_bounded(
    stream: BinaryIO,
    target: bytearray,
    limit: int,
    exceeded: threading.Event,
) -> None:
    with stream:
        while chunk := stream.read(64 * 1024):
            remaining = limit + 1 - len(target)
            if remaining > 0:
                target.extend(chunk[:remaining])
            if len(target) > limit:
                exceeded.set()


def _drain_tail(stream: BinaryIO, target: bytearray, limit: int) -> None:
    with stream:
        while chunk := stream.read(16 * 1024):
            target.extend(chunk)
            if len(target) > limit:
                del target[:-limit]


def _terminate_and_reap(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is not None:
        return
    _signal_process(process, signal.SIGTERM)
    try:
        process.wait(timeout=_TERMINATE_GRACE_SECONDS)
    except subprocess.TimeoutExpired:
        _signal_process(process, _FORCE_KILL_SIGNAL)
        with suppress(subprocess.TimeoutExpired):
            process.wait(timeout=_TERMINATE_GRACE_SECONDS)


def _signal_process(process: subprocess.Popen[bytes], sig: int) -> None:
    pid = getattr(process, "pid", None)
    if os.name == "posix" and isinstance(pid, int):
        with suppress(ProcessLookupError):
            _kill_process_group(pid, sig)
        return
    if sig == signal.SIGTERM:
        with suppress(OSError):
            process.terminate()
    else:
        with suppress(OSError):
            process.kill()


def _kill_process_group(pid: int, sig: int) -> None:
    killpg = getattr(os, "killpg", None)
    if callable(killpg):
        killpg(pid, sig)

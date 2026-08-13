"""Ports for lazy media-format discovery and exact stream acquisition."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from noxflow.domain.media import MediaFormat, VideoOutputPlan


@dataclass(frozen=True, slots=True)
class DownloadProgress:
    """A trustworthy yt-dlp progress sample; unknown values remain ``None``."""

    downloaded_bytes: int
    total_bytes: int | None = None
    speed_bytes_per_second: float | None = None
    eta_seconds: float | None = None

    @property
    def fraction(self) -> float | None:
        if self.total_bytes is None or self.total_bytes <= 0:
            return None
        return min(1.0, self.downloaded_bytes / self.total_bytes)


@dataclass(frozen=True, slots=True)
class DownloadedMediaStreams:
    """Files produced in caller-owned staging, before processing or publication."""

    video_path: Path
    audio_path: Path | None = None

    @property
    def paths(self) -> tuple[Path, ...]:
        return (self.video_path,) if self.audio_path is None else (self.video_path, self.audio_path)


class MediaDownloadPort(Protocol):
    """Boundary for on-demand discovery and exact yt-dlp stream downloads."""

    def prepare(self) -> None: ...

    def discover_formats(self, video_id: str) -> tuple[MediaFormat, ...]: ...

    def download_video_streams(
        self,
        video_id: str,
        plan: VideoOutputPlan,
        staging_directory: Path,
        *,
        is_cancelled: Callable[[], bool],
        on_progress: Callable[[DownloadProgress], None] | None = None,
    ) -> DownloadedMediaStreams: ...

    def download_audio_stream(
        self,
        video_id: str,
        format_id: str,
        staging_directory: Path,
        *,
        is_cancelled: Callable[[], bool],
        on_progress: Callable[[DownloadProgress], None] | None = None,
    ) -> Path: ...

    def download_thumbnail(
        self,
        video_id: str,
        staging_directory: Path,
        *,
        is_cancelled: Callable[[], bool],
    ) -> Path: ...

    def cancel(self) -> None: ...

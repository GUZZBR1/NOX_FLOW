"""Typed filesystem and persistence contracts for verified M5 media artifacts."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from math import isfinite
from pathlib import Path
from typing import Protocol

type MediaVerifier = Callable[[Path], bool]
type CancellationCheck = Callable[[], bool]


class MediaArtifactType(StrEnum):
    VIDEO = "video"
    AUDIO = "audio"


class MediaIntegrityState(StrEnum):
    DUPLICATE = "duplicate"
    MISSING = "missing"
    INVALID = "invalid"


class MediaPublicationState(StrEnum):
    PUBLISHED = "published"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class MediaArtifactKey:
    """Complete logical identity; distinct qualities and bitrates cannot alias."""

    video_external_id: str
    artifact_type: MediaArtifactType
    profile_key: str
    target_container: str
    schema_version: str = "m5-v1"
    target_height: int | None = None
    target_fps: float | None = None
    video_codec: str | None = None
    audio_codec: str | None = None
    audio_bitrate_kbps: int | None = None
    format_selector: str | None = None

    def __post_init__(self) -> None:
        for value in (
            self.video_external_id,
            self.profile_key,
            self.target_container,
            self.schema_version,
        ):
            if not value.strip():
                raise ValueError("media artifact identity fields must not be empty")
        container = self.target_container.strip().lower().lstrip(".")
        if not container.isalnum() or len(container) > 16:
            raise ValueError("target_container must be a safe token")
        object.__setattr__(self, "target_container", container)
        if self.target_height is not None and self.target_height <= 0:
            raise ValueError("target_height must be positive")
        if self.target_fps is not None and (not isfinite(self.target_fps) or self.target_fps <= 0):
            raise ValueError("target_fps must be positive")
        if self.audio_bitrate_kbps is not None and self.audio_bitrate_kbps <= 0:
            raise ValueError("audio_bitrate_kbps must be positive")
        if self.artifact_type is MediaArtifactType.AUDIO:
            if container != "mp3" or self.audio_bitrate_kbps is None:
                raise ValueError("audio artifacts require MP3 and an explicit bitrate")
            if self.target_height is not None or self.video_codec is not None:
                raise ValueError("audio artifact identity cannot contain video targets")
        elif self.target_height is None:
            raise ValueError("video artifact identity requires target_height")

    @property
    def identity_key(self) -> str:
        payload = {
            "artifact_type": self.artifact_type.value,
            "audio_bitrate_kbps": self.audio_bitrate_kbps,
            "audio_codec": self.audio_codec,
            "format_selector": self.format_selector,
            "profile_key": self.profile_key,
            "schema_version": self.schema_version,
            "target_container": self.target_container,
            "target_fps": self.target_fps,
            "target_height": self.target_height,
            "video_codec": self.video_codec,
        }
        canonical = json.dumps(payload, ensure_ascii=True, separators=(",", ":"), sort_keys=True)
        return hashlib.sha256(canonical.encode("ascii")).hexdigest()


@dataclass(frozen=True, slots=True)
class MediaSpaceEstimate:
    download_bytes: int
    output_bytes: int
    processing_bytes: int = 0
    exact: bool = False
    safety_ratio: float = 0.15
    minimum_margin_bytes: int = 64 * 1024 * 1024

    def __post_init__(self) -> None:
        if min(self.download_bytes, self.output_bytes, self.processing_bytes) < 0:
            raise ValueError("space estimate components cannot be negative")
        if not 0 <= self.safety_ratio <= 1:
            raise ValueError("safety_ratio must be between zero and one")
        if self.minimum_margin_bytes < 0:
            raise ValueError("minimum_margin_bytes cannot be negative")

    @property
    def payload_bytes(self) -> int:
        return self.download_bytes + self.output_bytes + self.processing_bytes

    @property
    def margin_bytes(self) -> int:
        return max(self.minimum_margin_bytes, int(self.payload_bytes * self.safety_ratio))

    @property
    def required_bytes(self) -> int:
        return self.payload_bytes + self.margin_bytes


@dataclass(frozen=True, slots=True)
class MediaSpaceCheck:
    free_bytes: int
    required_bytes: int
    estimate_exact: bool

    @property
    def sufficient(self) -> bool:
        return self.free_bytes >= self.required_bytes


@dataclass(frozen=True, slots=True)
class MediaStagingArea:
    token: str
    directory: Path


@dataclass(frozen=True, slots=True)
class MediaDestination:
    title: str
    video_id: str
    channel: str | None = None
    upload_date: date | None = None


@dataclass(frozen=True, slots=True)
class MediaArtifactInspection:
    state: MediaIntegrityState
    relative_path: Path
    size_bytes: int | None = None


@dataclass(frozen=True, slots=True)
class MediaPublicationResult:
    state: MediaPublicationState
    relative_path: Path | None = None
    size_bytes: int | None = None


@dataclass(frozen=True, slots=True)
class MediaArtifactRecord:
    id: str
    key: MediaArtifactKey
    status: str
    integrity: str
    relative_path: str | None
    size_bytes: int | None
    error_code: str | None
    created_at: datetime
    updated_at: datetime


class MediaStorage(Protocol):
    def check_space(self, estimate: MediaSpaceEstimate) -> MediaSpaceCheck: ...

    def require_space(self, estimate: MediaSpaceEstimate) -> MediaSpaceCheck: ...

    def checkpoint_space(self, minimum_free_bytes: int) -> int: ...

    def create_staging(self, key: MediaArtifactKey) -> MediaStagingArea: ...

    def inspect(
        self, relative_path: Path, *, expected_size: int, verifier: MediaVerifier
    ) -> MediaArtifactInspection: ...

    def publish(
        self,
        staging: MediaStagingArea,
        source: Path,
        key: MediaArtifactKey,
        destination: MediaDestination,
        *,
        verifier: MediaVerifier,
        is_cancelled: CancellationCheck | None = None,
    ) -> MediaPublicationResult:
        """Consume one owned staging area, cleaning it on every terminal outcome."""
        ...

    def cleanup(self, staging: MediaStagingArea | None = None) -> None: ...


class MediaArtifactRegistry(Protocol):
    def find_media_artifact(self, key: MediaArtifactKey) -> MediaArtifactRecord | None: ...

    def register_media_artifact(
        self, key: MediaArtifactKey, *, relative_path: str, size_bytes: int
    ) -> MediaArtifactRecord: ...

    def update_media_artifact_state(
        self,
        key: MediaArtifactKey,
        *,
        status: str,
        integrity: str = "unknown",
        relative_path: str | None = None,
        size_bytes: int | None = None,
        error_code: str | None = None,
    ) -> MediaArtifactRecord: ...

    def mark_media_artifact_missing(self, key: MediaArtifactKey) -> MediaArtifactRecord | None: ...

    def mark_media_artifact_invalid(self, key: MediaArtifactKey) -> MediaArtifactRecord | None: ...

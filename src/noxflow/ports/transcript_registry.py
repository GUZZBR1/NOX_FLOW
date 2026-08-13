"""Persistence boundary for transcript discovery and generated artifacts."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class DiscoveredSubtitleTrack:
    language: str
    track_type: str
    display_name: str | None = None
    is_original: bool = False
    source_format: str | None = None
    source_reference: str | None = None
    availability: str = "available"


@dataclass(frozen=True, slots=True)
class TranscriptArtifactKey:
    video_external_id: str
    artifact_type: str
    language: str
    track_type: str
    transcript_format: str
    schema_version: str


class TranscriptArtifact(Protocol):
    @property
    def status(self) -> str: ...

    @property
    def relative_path(self) -> str | None: ...

    @property
    def size_bytes(self) -> int | None: ...


class TranscriptRegistryPort(Protocol):
    def upsert_video(self, *, external_id: str, title: str | None = None) -> object: ...

    def upsert_subtitle_tracks(
        self,
        *,
        video_external_id: str,
        tracks: Sequence[DiscoveredSubtitleTrack],
        mark_others_unavailable: bool = True,
    ) -> tuple[object, ...]: ...

    def find_transcript_artifact(self, key: TranscriptArtifactKey) -> TranscriptArtifact | None: ...

    def register_transcript_artifact(
        self, key: TranscriptArtifactKey, *, relative_path: str, size_bytes: int
    ) -> TranscriptArtifact: ...

    def mark_transcript_artifact_missing(
        self, key: TranscriptArtifactKey
    ) -> TranscriptArtifact | None: ...

    def mark_transcript_artifact_invalid(
        self, key: TranscriptArtifactKey
    ) -> TranscriptArtifact | None: ...

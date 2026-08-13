from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Protocol

from noxflow.ports.transcript_registry import TranscriptArtifactKey as TranscriptArtifactKey

type ArtifactValidator = Callable[[str], bool]
type CancellationCheck = Callable[[], bool]


class ArtifactIntegrityState(StrEnum):
    DUPLICATE = "duplicate"
    MISSING = "missing"
    INVALID = "invalid"


class PublicationState(StrEnum):
    PUBLISHED = "published"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class ArtifactInspection:
    state: ArtifactIntegrityState
    relative_path: Path
    size_bytes: int | None = None


@dataclass(frozen=True, slots=True)
class PublicationResult:
    state: PublicationState
    relative_path: Path | None = None
    size_bytes: int | None = None


class TranscriptStorage(Protocol):
    def inspect(
        self,
        relative_path: Path,
        *,
        expected_size: int,
        validator: ArtifactValidator,
    ) -> ArtifactInspection: ...

    def publish(
        self,
        key: TranscriptArtifactKey,
        title: str,
        content: str,
        *,
        validator: ArtifactValidator,
        is_cancelled: CancellationCheck | None = None,
    ) -> PublicationResult: ...

    def cleanup(self) -> None: ...

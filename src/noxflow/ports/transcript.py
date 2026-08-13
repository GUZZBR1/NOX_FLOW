"""Ports for discovering and obtaining existing YouTube transcripts."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from noxflow.domain.transcript import SubtitleTrack


@dataclass(frozen=True, slots=True)
class TranscriptSource:
    """Bounded UTF-8 subtitle source returned by an external adapter."""

    source_format: str
    content: str


class TranscriptSourcePort(Protocol):
    """Port for exact-track discovery and subtitle-only acquisition."""

    def prepare(self) -> None: ...

    def discover(self, video_id: str) -> tuple[SubtitleTrack, ...]: ...

    def obtain(
        self,
        track: SubtitleTrack,
        *,
        is_cancelled: Callable[[], bool],
    ) -> TranscriptSource: ...

    def cancel(self) -> None: ...

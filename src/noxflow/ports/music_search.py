from __future__ import annotations

from typing import Protocol

from noxflow.domain.music import SongCandidate


class MusicSearchPort(Protocol):
    """Text search over public videos. Implementations never download media."""

    def search(self, query: str, *, limit: int) -> tuple[SongCandidate, ...]: ...

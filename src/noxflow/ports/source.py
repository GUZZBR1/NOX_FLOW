"""Ports (protocols) for the multi-item source analysis."""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol

from noxflow.domain.source import SourceItem, SourceRef


class SourceAnalysisPort(Protocol):
    """Adapter contract for analyzing a playlist or a channel.

    The implementation MUST call ``on_item`` synchronously as soon as each
    item is parsed. ``on_item`` MAY be invoked from a non-Qt thread; the
    application layer is responsible for marshaling signals to the GUI.
    """

    def prepare(self) -> None: ...

    def analyze(
        self,
        source: SourceRef,
        *,
        on_item: Callable[[SourceItem], None],
        is_cancelled: Callable[[], bool],
    ) -> None: ...

    def cancel(self) -> None: ...

"""Source analysis use case (playlists and channels)."""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from noxflow.domain.source import (
    SourceAnalysisError,
    SourceAnalysisErrorCode,
    SourceAnalysisState,
    SourceItem,
    SourceRef,
)
from noxflow.ports.source import SourceAnalysisPort

_LOG = logging.getLogger(__name__)

# Batching constants. Values are small and deterministic; tests rely on them.
BATCH_MIN_WINDOW_MS: int = 16
BATCH_MAX_ITEMS: int = 64

_RECOVERABLE_ERROR_CODES: frozenset[SourceAnalysisErrorCode] = frozenset(
    {
        SourceAnalysisErrorCode.NETWORK,
        SourceAnalysisErrorCode.TIMEOUT,
        SourceAnalysisErrorCode.NO_RESULTS,
        SourceAnalysisErrorCode.PROCESS_FAILED,
    }
)


@dataclass(frozen=True, slots=True)
class SourceAnalysisResult:
    state: SourceAnalysisState
    source: SourceRef | None
    items: tuple[SourceItem, ...] = field(default_factory=tuple)
    error: SourceAnalysisError | None = None
    analyzed_count: int = 0


class SourceAnalysis:
    """Use case orchestrating a streaming source analysis.

    A *generation* token is maintained: each call to :meth:`analyze`
    invalidates the previous execution. The adapter still receives
    ``on_item`` callbacks; if their generation no longer matches, they
    are silently dropped. The use case batches the callbacks and flushes
    a tuple to ``on_batch`` so the view receives at most a few dozen
    signals per second even with thousands of items.
    """

    def __init__(self, port: SourceAnalysisPort) -> None:
        self._port = port
        self._generation = 0
        self._lock = threading.Lock()
        self._current_cancelled: threading.Event | None = None
        self._cancel_requested = False

    @property
    def generation(self) -> int:
        with self._lock:
            return self._generation

    def prepare(self) -> None:
        self._port.prepare()
        with self._lock:
            self._cancel_requested = False

    def cancel(self) -> None:
        with self._lock:
            event = self._current_cancelled
            self._generation += 1
            self._cancel_requested = True
        if event is not None:
            event.set()
        self._port.cancel()

    def analyze(
        self,
        source: SourceRef,
        *,
        on_batch: Callable[[tuple[SourceItem, ...]], None],
        is_cancelled: Callable[[], bool] | None = None,
    ) -> SourceAnalysisResult:
        """Run an analysis. ``on_batch`` is invoked one or more times."""
        with self._lock:
            self._generation += 1
            generation = self._generation
            event = threading.Event()
            if self._cancel_requested:
                event.set()
            self._current_cancelled = event

        def is_cancelled_impl() -> bool:
            if event.is_set():
                return True
            current = self._current_generation()
            if current is not None and current != generation:
                return True
            return bool(is_cancelled()) if is_cancelled is not None else False

        items_buffer: list[SourceItem] = []
        collected_items: list[SourceItem] = []
        seen_ids: set[str] = set()
        items_lock = threading.Lock()
        last_flush_ms = _now_ms()

        def flush(force: bool = False) -> None:
            nonlocal last_flush_ms
            with items_lock:
                if not items_buffer:
                    return
                if (
                    not force
                    and len(items_buffer) < BATCH_MAX_ITEMS
                    and _now_ms() - last_flush_ms < BATCH_MIN_WINDOW_MS
                ):
                    return
                if is_cancelled_impl() and not force:
                    items_buffer.clear()
                    return
                batch = tuple(items_buffer)
                items_buffer.clear()
            last_flush_ms = _now_ms()
            try:
                on_batch(batch)
            except Exception:
                _LOG.exception("Falha ao processar lote de itens de origem")

        def on_item(item: SourceItem) -> None:
            if is_cancelled_impl():
                return
            with items_lock:
                if item.video_id in seen_ids:
                    return
                seen_ids.add(item.video_id)
                collected_items.append(item)
                items_buffer.append(item)
            flush(force=False)

        try:
            self._port.analyze(source, on_item=on_item, is_cancelled=is_cancelled_impl)
        except SourceAnalysisError as exc:
            flush(force=True)
            if exc.code is SourceAnalysisErrorCode.CANCELLED:
                state = SourceAnalysisState.CANCELLED_PARTIAL
            elif exc.code in _RECOVERABLE_ERROR_CODES:
                state = SourceAnalysisState.RECOVERABLE_ERROR
            else:
                state = SourceAnalysisState.FATAL_ERROR
            return SourceAnalysisResult(
                state=state,
                source=source,
                items=tuple(collected_items),
                error=exc,
                analyzed_count=len(collected_items),
            )
        except Exception:
            flush(force=True)
            _LOG.exception("Falha interna na análise de origem")
            return SourceAnalysisResult(
                state=SourceAnalysisState.FATAL_ERROR,
                source=source,
                items=tuple(collected_items),
                error=SourceAnalysisError(
                    code=SourceAnalysisErrorCode.INTERNAL,
                    user_message="Ocorreu uma falha interna durante a análise.",
                ),
                analyzed_count=len(collected_items),
            )

        flush(force=True)
        if is_cancelled_impl():
            return SourceAnalysisResult(
                state=SourceAnalysisState.CANCELLED_PARTIAL,
                source=source,
                items=tuple(collected_items),
                analyzed_count=len(collected_items),
            )
        return SourceAnalysisResult(
            state=SourceAnalysisState.COMPLETED,
            source=source,
            items=tuple(collected_items),
            analyzed_count=len(collected_items),
        )

    def _current_generation(self) -> int | None:
        with self._lock:
            return self._generation


def _now_ms() -> int:
    return time.monotonic_ns() // 1_000_000

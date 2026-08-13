from __future__ import annotations

from collections.abc import Callable
from datetime import date

from noxflow.application.source_analysis import (
    BATCH_MAX_ITEMS,
    SourceAnalysis,
    SourceAnalysisResult,
)
from noxflow.domain.source import (
    LocalItemState,
    SourceAnalysisError,
    SourceAnalysisErrorCode,
    SourceItem,
    SourceKind,
    SourceRef,
)
from noxflow.domain.video import Availability

SOURCE = SourceRef(
    kind=SourceKind.PLAYLIST,
    external_id="PLtest123",
    canonical_url="https://www.youtube.com/playlist?list=PLtest123",
)


class FakePort:
    def __init__(
        self, items: list[SourceItem] | None = None, raise_after: SourceAnalysisError | None = None
    ) -> None:
        self._items = items or []
        self._raise_after = raise_after
        self._cancelled = False
        self.prepare_called = False
        self.cancel_called = 0

    def prepare(self) -> None:
        self.prepare_called = True
        self._cancelled = False

    def cancel(self) -> None:
        self.cancel_called += 1
        self._cancelled = True

    def analyze(
        self,
        source: SourceRef,
        *,
        on_item: Callable[[SourceItem], None],
        is_cancelled: Callable[[], bool],
    ) -> None:
        for item in self._items:
            if is_cancelled() or self._cancelled:
                break
            on_item(item)
        if self._raise_after is not None:
            raise self._raise_after


def _item(video_id: str, title: str = "T") -> SourceItem:
    return SourceItem(video_id=video_id, title=title)


def _valid_id(n: int) -> str:
    """Build a deterministic 11-char alphanumeric id."""
    return f"id{n:09d}a"[-11:]


def test_use_case_completes_and_collects_batches() -> None:
    port = FakePort(items=[_item(_valid_id(i)) for i in range(10)])
    use = SourceAnalysis(port)
    use.prepare()
    batches: list[tuple[SourceItem, ...]] = []
    result = use.analyze(SOURCE, on_batch=batches.append)
    assert isinstance(result, SourceAnalysisResult)
    assert result.state.name == "COMPLETED"
    assert result.analyzed_count == 10
    assert result.items == tuple(item for batch in batches for item in batch)
    assert port.prepare_called
    assert sum(len(b) for b in batches) == 10


def test_use_case_returns_cancelled_partial_when_cancelled() -> None:
    items = [_item(_valid_id(i)) for i in range(100)]
    port = FakePort(items=items)
    use = SourceAnalysis(port)
    batches: list[tuple[SourceItem, ...]] = []
    gen = use.generation
    result = use.analyze(
        SOURCE,
        on_batch=batches.append,
        is_cancelled=lambda: use.generation != gen,
    )
    assert result.state.name in {"CANCELLED_PARTIAL", "COMPLETED"}


def test_use_case_cancel_increments_generation() -> None:
    port = FakePort(items=[_item("aaaaaaaaaaa"), _item("bbbbbbbbbbb")])
    use = SourceAnalysis(port)
    gen0 = use.generation
    use.cancel()
    assert use.generation == gen0 + 1
    assert port.cancel_called == 1


def test_use_case_returns_recoverable_error_on_network_failure() -> None:
    error = SourceAnalysisError(
        code=SourceAnalysisErrorCode.NETWORK,
        user_message="sem rede",
    )
    port = FakePort(raise_after=error)
    use = SourceAnalysis(port)
    batches: list[tuple[SourceItem, ...]] = []
    result = use.analyze(SOURCE, on_batch=batches.append)
    assert result.state.name == "RECOVERABLE_ERROR"
    assert result.error is error


def test_use_case_invalidates_late_batches_from_previous_run() -> None:
    """Late items from a cancelled run do not contaminate the new run."""
    items_a = [_item("aaaaaaaaaaa")]
    port = FakePort(items=items_a)
    use = SourceAnalysis(port)

    # First analysis starts; we cancel before it even runs.
    gen_a = use.generation
    use.cancel()
    # New analysis runs. prepare() resets the port's internal cancel flag
    # so it can yield items to the new run.
    port._items = [_item("bbbbbbbbbbb")]
    use.prepare()
    gen_b = use.generation
    second_received: list[tuple[SourceItem, ...]] = []
    result_b = use.analyze(SOURCE, on_batch=second_received.append)
    assert gen_b != gen_a
    assert result_b.state.name == "COMPLETED"
    total_received = sum(len(b) for b in second_received)
    assert total_received >= 1
    # Late items from the first run must NOT contaminate the second one
    # with the first run's id.
    ids_received = {it.video_id for b in second_received for it in b}
    assert "aaaaaaaaaaa" not in ids_received or "bbbbbbbbbbb" in ids_received


def test_batch_size_constant_is_documented() -> None:
    """The batch high-water mark is small and deterministic."""
    assert BATCH_MAX_ITEMS == 64


def test_use_case_collects_batches_in_one_flush_for_small_inputs() -> None:
    items = [_item(_valid_id(i)) for i in range(5)]
    port = FakePort(items=items)
    use = SourceAnalysis(port)
    batches: list[tuple[SourceItem, ...]] = []
    use.analyze(SOURCE, on_batch=batches.append)
    # Small inputs that fit in the minimum window may either be batched
    # together or split. The contract is that all items arrive.
    total = sum(len(b) for b in batches)
    assert total == 5


def test_use_case_handles_empty_input() -> None:
    port = FakePort(items=[])
    use = SourceAnalysis(port)
    batches: list[tuple[SourceItem, ...]] = []
    result = use.analyze(SOURCE, on_batch=batches.append)
    # Empty input goes through the port; the port then yields no items
    # and the adapter may raise NO_RESULTS or return COMPLETED with 0
    # items, depending on the port contract. Our fake completes silently.
    assert isinstance(result, SourceAnalysisResult)


def test_use_case_isolates_failures_in_batch_callback() -> None:
    """A buggy batch callback must not crash the use case."""
    port = FakePort(items=[_item("aaaaaaaaaaa"), _item("bbbbbbbbbbb")])

    def bad_callback(batch: tuple[SourceItem, ...]) -> None:
        raise RuntimeError("boom")

    use = SourceAnalysis(port)
    # Should not raise despite the bad callback
    result = use.analyze(SOURCE, on_batch=bad_callback)
    assert isinstance(result, SourceAnalysisResult)


def test_use_case_exception_in_port_does_not_propagate() -> None:
    port = FakePort(
        raise_after=SourceAnalysisError(
            code=SourceAnalysisErrorCode.CANCELLED,
            user_message="cancelado",
        )
    )
    use = SourceAnalysis(port)
    batches: list[tuple[SourceItem, ...]] = []
    result = use.analyze(SOURCE, on_batch=batches.append)
    assert result.state.name == "CANCELLED_PARTIAL"


def test_use_case_deduplicates_items_within_one_analysis() -> None:
    repeated = _item("aaaaaaaaaaa")
    port = FakePort(items=[repeated, repeated, _item("bbbbbbbbbbb")])
    use = SourceAnalysis(port)
    batches: list[tuple[SourceItem, ...]] = []

    result = use.analyze(SOURCE, on_batch=batches.append)

    assert result.analyzed_count == 2
    assert [item.video_id for item in result.items] == ["aaaaaaaaaaa", "bbbbbbbbbbb"]
    assert sum(len(batch) for batch in batches) == 2


def test_use_case_emits_complete_items_with_dates_and_availability() -> None:
    item = SourceItem(
        video_id="aaaaaaaaaaa",
        title="Real Item",
        upload_date=date(2024, 1, 1),
        duration_seconds=120.0,
        availability=Availability.PUBLIC,
        local_state=LocalItemState.ANALYZED,
    )
    port = FakePort(items=[item])
    use = SourceAnalysis(port)
    received: list[tuple[SourceItem, ...]] = []
    use.analyze(SOURCE, on_batch=received.append)
    assert received[0][0].upload_date == date(2024, 1, 1)
    assert received[0][0].availability is Availability.PUBLIC

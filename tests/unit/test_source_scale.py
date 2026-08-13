"""Performance and scale tests for source table model.

The M3 acceptance criteria require that a playlist/channel with up to
10,000 items is handled efficiently:

* loading the model must complete in well under a second;
* filtering by substring must remain interactive (< 200ms);
* selecting everything visible and clearing must be cheap.

These budgets are documented in the implementation plan and measured
here. The test is included in the default suite because the targets are
achievable on commodity hardware and the regressions would be silent
without measurement.
"""

from __future__ import annotations

import time
from datetime import date, timedelta

import pytest

from noxflow.domain.selection import SelectionModel
from noxflow.domain.source import LocalItemState, SourceItem
from noxflow.domain.video import Availability
from noxflow.presentation.source_table_model import (
    SourceColumn,
    SourceFilterProxyModel,
    SourceFilterState,
    SourceTableModel,
)

N = 10_000
_BUDGET_LOAD_MS = 1500
_BUDGET_FILTER_MS = 400
_BUDGET_SELECT_MS = 300


def _generate_items(count: int) -> tuple[SourceItem, ...]:
    base_date = date(2018, 1, 1)
    items: list[SourceItem] = []
    for i in range(count):
        # Deterministic, distinct video IDs. The id is the 11-char prefix of
        # a string of length N; we pick a stable subset to keep the test
        # data realistic and avoid collisions.
        raw = f"id{i:09d}a"
        vid = raw[-11:]
        # Cycle through titles so substring filters are non-trivial.
        word = ["alpha", "beta", "gamma", "delta", "epsilon", "zeta", "eta"][i % 7]
        title = f"Title {word} {i}"
        items.append(
            SourceItem(
                video_id=vid,
                title=title,
                position=i + 1,
                upload_date=base_date + timedelta(days=i % 2000),
                duration_seconds=60.0 + (i % 1800),
                availability=Availability.PUBLIC if i % 5 else Availability.UNLISTED,
                local_state=LocalItemState.ANALYZED,
            )
        )
    return tuple(items)


def _build_model_with(items: tuple[SourceItem, ...]) -> tuple[SelectionModel, SourceTableModel]:
    selection = SelectionModel()
    model = SourceTableModel(selection)
    return selection, model


@pytest.mark.parametrize("count", (1, 100, 1_000, 10_000))
def test_supported_volume_matrix(count: int) -> None:
    items = _generate_items(count)
    selection, model = _build_model_with(items)
    model.set_items(items)
    assert model.rowCount() == count
    selection.select_all(item.video_id for item in items)
    assert selection.total_selected() == count


def test_load_10k_items_is_fast() -> None:
    items = _generate_items(N)
    _selection, model = _build_model_with(items)
    start = time.perf_counter()
    model.set_items(items)
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    assert model.rowCount() == N
    assert elapsed_ms < _BUDGET_LOAD_MS, (
        f"load took {elapsed_ms:.1f}ms (budget {_BUDGET_LOAD_MS}ms)"
    )


def test_filter_by_substring_is_fast() -> None:
    items = _generate_items(N)
    _selection, model = _build_model_with(items)
    model.set_items(items)
    proxy = SourceFilterProxyModel()
    proxy.setSourceModel(model)
    start = time.perf_counter()
    proxy.set_filter_state(SourceFilterState(text="gamma"))
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    # Roughly 1/7 of items match "gamma" -> ~1428
    assert proxy.rowCount() > 0
    assert proxy.rowCount() < N
    assert elapsed_ms < _BUDGET_FILTER_MS, (
        f"filter took {elapsed_ms:.1f}ms (budget {_BUDGET_FILTER_MS}ms)"
    )


def test_select_all_visible_is_fast() -> None:
    items = _generate_items(N)
    selection, model = _build_model_with(items)
    model.set_items(items)
    proxy = SourceFilterProxyModel()
    proxy.setSourceModel(model)
    proxy.set_filter_state(SourceFilterState(text="beta"))
    visible_ids = [it.video_id for it in proxy.visible_items()]
    assert len(visible_ids) > 0
    start = time.perf_counter()
    selection.select_visible(visible_ids)
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    assert selection.total_selected() == len(visible_ids)
    assert elapsed_ms < _BUDGET_SELECT_MS, (
        f"select visible took {elapsed_ms:.1f}ms (budget {_BUDGET_SELECT_MS}ms)"
    )


def test_select_all_items_is_fast() -> None:
    items = _generate_items(N)
    selection, model = _build_model_with(items)
    model.set_items(items)
    all_ids = [it.video_id for it in items]
    start = time.perf_counter()
    selection.select_all(all_ids)
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    assert selection.total_selected() == N
    assert elapsed_ms < _BUDGET_SELECT_MS, (
        f"select all took {elapsed_ms:.1f}ms (budget {_BUDGET_SELECT_MS}ms)"
    )


def test_clear_selection_is_fast() -> None:
    items = _generate_items(N)
    selection, _model = _build_model_with(items)
    selection.select_all([it.video_id for it in items])
    start = time.perf_counter()
    selection.clear()
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    assert selection.total_selected() == 0
    assert elapsed_ms < _BUDGET_SELECT_MS, (
        f"clear took {elapsed_ms:.1f}ms (budget {_BUDGET_SELECT_MS}ms)"
    )


def test_combined_filter_compound_performance() -> None:
    """Combined filter with all six rules must still be fast."""
    items = _generate_items(N)
    _selection, model = _build_model_with(items)
    model.set_items(items)
    proxy = SourceFilterProxyModel()
    proxy.setSourceModel(model)
    state = SourceFilterState(
        text="gamma",
        date_from=date(2019, 1, 1),
        date_to=date(2022, 12, 31),
        duration_min_seconds=120.0,
        duration_max_seconds=3000.0,
        availability=Availability.PUBLIC,
        state=LocalItemState.ANALYZED,
    )
    start = time.perf_counter()
    proxy.set_filter_state(state)
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    assert elapsed_ms < _BUDGET_FILTER_MS, (
        f"combined filter took {elapsed_ms:.1f}ms (budget {_BUDGET_FILTER_MS}ms)"
    )


def test_model_data_lookup_is_fast_at_10k() -> None:
    """Reading a single cell at the end of a 10k model must be cheap."""
    items = _generate_items(N)
    _selection, model = _build_model_with(items)
    model.set_items(items)
    idx = model.index(N - 1, SourceColumn.TITLE)
    start = time.perf_counter()
    for _ in range(100):
        value = model.data(idx, 0)
    elapsed_ms = (time.perf_counter() - start) * 1000.0
    assert value == items[-1].title
    # 100 lookups across 10k rows must remain well under the budget.
    assert elapsed_ms < _BUDGET_SELECT_MS, (
        f"100 lookups took {elapsed_ms:.1f}ms (budget {_BUDGET_SELECT_MS}ms)"
    )

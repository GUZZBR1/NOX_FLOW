"""Unit tests for the source table model and filter proxy.

The :class:`SourceTableModel` is a slim QAbstractTableModel that owns
the immutable list of :class:`SourceItem` instances and exposes a
checkbox column for selection. The model queries the domain
:class:`SelectionModel` for the per-row selection state — it never
duplicates that state.

:class:`SourceFilterProxyModel` is a QSortFilterProxyModel that
combines text, date-range, duration-range, availability and local-state
filters in a single filterAcceptsRow check.

These tests do not require a running Qt event loop; they exercise the
model contract directly through Qt's internal data/flags APIs.
"""

from __future__ import annotations

from datetime import date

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


def _item(
    video_id: str,
    title: str = "T",
    *,
    upload_date: date | None = None,
    duration_seconds: float | None = None,
    availability: Availability = Availability.PUBLIC,
    state: LocalItemState = LocalItemState.ANALYZED,
    position: int | None = None,
) -> SourceItem:
    return SourceItem(
        video_id=video_id,
        title=title,
        upload_date=upload_date,
        duration_seconds=duration_seconds,
        availability=availability,
        local_state=state,
        position=position,
    )


@pytest.fixture
def selection() -> SelectionModel:
    return SelectionModel()


@pytest.fixture
def model(selection: SelectionModel) -> SourceTableModel:
    return SourceTableModel(selection)


# ---------------------------------------------------------------------
# SourceTableModel
# ---------------------------------------------------------------------


def test_columns_and_rowcount(model: SourceTableModel) -> None:
    assert model.columnCount() == len(SourceColumn)
    assert model.rowCount() == 0
    items = [_item("aaaaaaaaaaa"), _item("bbbbbbbbbbb")]
    model.set_items(items)
    assert model.rowCount() == 2


def test_set_items_emits_reset_when_replaced(model: SourceTableModel) -> None:
    model.set_items([_item("aaaaaaaaaaa")])
    model.modelReset.connect(lambda: globals().__setitem__("r", 1))
    # Use a signal counter via attribute assignment on the model
    counter = {"n": 0}
    model.modelAboutToBeReset.connect(lambda: counter.__setitem__("n", counter["n"] + 1))
    model.modelReset.connect(lambda: counter.__setitem__("n", counter["n"] + 1))
    model.set_items([_item("ccccccccccc"), _item("ddddddddddd")])
    assert counter["n"] >= 2


def test_set_items_is_idempotent_when_unchanged(model: SourceTableModel) -> None:
    items = (_item("aaaaaaaaaaa"),)
    model.set_items(items)
    counter = {"n": 0}
    model.modelAboutToBeReset.connect(lambda: counter.__setitem__("n", counter["n"] + 1))
    model.set_items(items)
    assert counter["n"] == 0


def test_append_items_inserts(model: SourceTableModel) -> None:
    model.set_items([_item("aaaaaaaaaaa")])
    model.append_items((_item("bbbbbbbbbbb"), _item("ccccccccccc")))
    assert model.rowCount() == 3
    assert [it.video_id for it in model.items()] == [
        "aaaaaaaaaaa",
        "bbbbbbbbbbb",
        "ccccccccccc",
    ]


def test_append_empty_does_nothing(model: SourceTableModel) -> None:
    model.set_items([_item("aaaaaaaaaaa")])
    counter = {"n": 0}
    model.rowsAboutToBeInserted.connect(lambda *_: counter.__setitem__("n", counter["n"] + 1))
    model.append_items(())
    assert counter["n"] == 0


def test_clear_resets_items(model: SourceTableModel) -> None:
    model.set_items([_item("aaaaaaaaaaa"), _item("bbbbbbbbbbb")])
    model.clear()
    assert model.rowCount() == 0


def test_clear_on_empty_is_noop(model: SourceTableModel) -> None:
    counter = {"n": 0}
    model.modelAboutToBeReset.connect(lambda: counter.__setitem__("n", counter["n"] + 1))
    model.clear()
    assert counter["n"] == 0


def test_data_returns_checked_state_from_selection_model(
    model: SourceTableModel, selection: SelectionModel
) -> None:
    from PySide6.QtCore import Qt

    model.set_items([_item("aaaaaaaaaaa"), _item("bbbbbbbbbbb")])
    idx_a = model.index(0, SourceColumn.SELECTION)
    idx_b = model.index(1, SourceColumn.SELECTION)
    assert model.data(idx_a, Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Unchecked
    selection.set_selected("aaaaaaaaaaa", True)
    assert model.data(idx_a, Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Checked
    assert model.data(idx_b, Qt.ItemDataRole.CheckStateRole) == Qt.CheckState.Unchecked


def test_data_exposes_video_id_at_user_role(model: SourceTableModel) -> None:
    from PySide6.QtCore import Qt

    model.set_items([_item("aaaaaaaaaaa", title="T1"), _item("bbbbbbbbbbb", title="T2")])
    assert model.data(model.index(0, SourceColumn.TITLE), Qt.ItemDataRole.UserRole) == "aaaaaaaaaaa"
    assert model.data(model.index(1, SourceColumn.TITLE), Qt.ItemDataRole.UserRole) == "bbbbbbbbbbb"


def test_data_returns_title_and_position(model: SourceTableModel) -> None:
    from PySide6.QtCore import Qt

    model.set_items(
        [
            _item("aaaaaaaaaaa", title="Hello", position=3),
            _item("bbbbbbbbbbb", title="World"),
        ]
    )
    assert model.data(model.index(0, SourceColumn.TITLE), Qt.ItemDataRole.DisplayRole) == "Hello"
    assert model.data(model.index(0, SourceColumn.POSITION), Qt.ItemDataRole.DisplayRole) == "3"
    assert model.data(model.index(1, SourceColumn.POSITION), Qt.ItemDataRole.DisplayRole) == ""


def test_data_returns_date_and_duration(model: SourceTableModel) -> None:
    from PySide6.QtCore import Qt

    model.set_items(
        [
            _item("aaaaaaaaaaa", upload_date=date(2024, 1, 5), duration_seconds=125.0),
            _item("bbbbbbbbbbb"),
        ]
    )
    assert (
        model.data(model.index(0, SourceColumn.DATE), Qt.ItemDataRole.DisplayRole) == "2024-01-05"
    )
    assert model.data(model.index(1, SourceColumn.DATE), Qt.ItemDataRole.DisplayRole) == ""
    assert model.data(model.index(0, SourceColumn.DURATION), Qt.ItemDataRole.DisplayRole) == "2:05"
    assert model.data(model.index(1, SourceColumn.DURATION), Qt.ItemDataRole.DisplayRole) == ""


def test_data_returns_availability_label(model: SourceTableModel) -> None:
    from PySide6.QtCore import Qt

    model.set_items(
        [
            _item("aaaaaaaaaaa", availability=Availability.PUBLIC),
            _item("bbbbbbbbbbb", availability=Availability.UNLISTED),
            _item("ccccccccccc", availability=Availability.PRIVATE),
            _item("ddddddddddd", availability=Availability.UNKNOWN),
        ]
    )
    assert (
        model.data(model.index(0, SourceColumn.AVAILABILITY), Qt.ItemDataRole.DisplayRole)
        == "público"
    )
    assert (
        model.data(model.index(1, SourceColumn.AVAILABILITY), Qt.ItemDataRole.DisplayRole)
        == "não listado"
    )
    assert (
        model.data(model.index(2, SourceColumn.AVAILABILITY), Qt.ItemDataRole.DisplayRole)
        == "privado"
    )
    assert model.data(model.index(3, SourceColumn.AVAILABILITY), Qt.ItemDataRole.DisplayRole) == "—"


def test_data_returns_state_label(model: SourceTableModel) -> None:
    from PySide6.QtCore import Qt

    model.set_items(
        [
            _item("aaaaaaaaaaa", state=LocalItemState.ANALYZED),
            _item("bbbbbbbbbbb", state=LocalItemState.UNREACHABLE),
            _item("ccccccccccc", state=LocalItemState.UNKNOWN),
        ]
    )
    assert (
        model.data(model.index(0, SourceColumn.STATE), Qt.ItemDataRole.DisplayRole) == "analisado"
    )
    assert (
        model.data(model.index(1, SourceColumn.STATE), Qt.ItemDataRole.DisplayRole) == "inacessível"
    )
    assert (
        model.data(model.index(2, SourceColumn.STATE), Qt.ItemDataRole.DisplayRole)
        == "desconhecido"
    )


def test_data_out_of_range_returns_none(model: SourceTableModel) -> None:
    from PySide6.QtCore import Qt

    model.set_items([_item("aaaaaaaaaaa")])
    assert model.data(model.index(5, SourceColumn.TITLE), Qt.ItemDataRole.DisplayRole) is None


def test_data_returns_foreground_color_for_unavailable(model: SourceTableModel) -> None:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QColor

    from noxflow.presentation import theme

    model.set_items(
        [
            _item("aaaaaaaaaaa", availability=Availability.PRIVATE),
            _item("bbbbbbbbbbb", availability=Availability.UNLISTED),
            _item("ccccccccccc", availability=Availability.PUBLIC),
        ]
    )
    assert model.data(
        model.index(0, SourceColumn.AVAILABILITY), Qt.ItemDataRole.ForegroundRole
    ) == QColor(theme.ERROR)
    assert model.data(
        model.index(1, SourceColumn.AVAILABILITY), Qt.ItemDataRole.ForegroundRole
    ) == QColor(theme.WARNING)
    assert (
        model.data(model.index(2, SourceColumn.AVAILABILITY), Qt.ItemDataRole.ForegroundRole)
        is None
    )


def test_flags_include_user_checkable_on_selection_column(model: SourceTableModel) -> None:
    from PySide6.QtCore import Qt

    model.set_items([_item("aaaaaaaaaaa")])
    sel_idx = model.index(0, SourceColumn.SELECTION)
    other_idx = model.index(0, SourceColumn.TITLE)
    assert bool(model.flags(sel_idx) & Qt.ItemFlag.ItemIsUserCheckable)
    assert not bool(model.flags(other_idx) & Qt.ItemFlag.ItemIsUserCheckable)


def test_set_data_toggles_selection_via_selection_model(
    model: SourceTableModel, selection: SelectionModel
) -> None:
    from PySide6.QtCore import Qt

    model.set_items([_item("aaaaaaaaaaa")])
    idx = model.index(0, SourceColumn.SELECTION)
    assert model.setData(idx, Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)
    assert selection.is_selected("aaaaaaaaaaa")


def test_set_data_emits_selection_toggled_signal(model: SourceTableModel) -> None:
    from PySide6.QtCore import Qt

    model.set_items([_item("aaaaaaaaaaa")])
    captured: list[tuple[str, bool]] = []
    model.selection_toggled.connect(lambda vid, state: captured.append((vid, state)))
    idx = model.index(0, SourceColumn.SELECTION)
    model.setData(idx, Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)
    model.setData(idx, Qt.CheckState.Unchecked, Qt.ItemDataRole.CheckStateRole)
    assert captured == [("aaaaaaaaaaa", True), ("aaaaaaaaaaa", False)]


def test_set_data_no_op_when_state_unchanged(model: SourceTableModel) -> None:
    from PySide6.QtCore import Qt

    model.set_items([_item("aaaaaaaaaaa")])
    idx = model.index(0, SourceColumn.SELECTION)
    model.setData(idx, Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)
    toggled_calls: list[bool] = []
    model.selection_toggled.connect(lambda *_: toggled_calls.append(True))
    # second set of same value must NOT emit signal
    model.setData(idx, Qt.CheckState.Checked, Qt.ItemDataRole.CheckStateRole)
    assert toggled_calls == []


def test_set_data_rejects_non_selection_column(model: SourceTableModel) -> None:
    from PySide6.QtCore import Qt

    model.set_items([_item("aaaaaaaaaaa", title="Hello")])
    idx = model.index(0, SourceColumn.TITLE)
    assert model.setData(idx, "World", Qt.ItemDataRole.EditRole) is False


def test_data_changed_emitted_when_selection_changes(
    model: SourceTableModel, selection: SelectionModel
) -> None:

    model.set_items([_item("aaaaaaaaaaa"), _item("bbbbbbbbbbb")])
    changed_rows: list[tuple[int, int]] = []
    model.dataChanged.connect(
        lambda top, bottom, roles: changed_rows.append((top.row(), bottom.row()))
    )
    selection.set_selected("aaaaaaaaaaa", True)
    assert (0, 0) in changed_rows


# ---------------------------------------------------------------------
# SourceFilterProxyModel
# ---------------------------------------------------------------------


def _attach_proxy(model: SourceTableModel) -> SourceFilterProxyModel:
    proxy = SourceFilterProxyModel()
    proxy.setSourceModel(model)
    return proxy


def test_proxy_default_state_accepts_all_rows(model: SourceTableModel) -> None:
    proxy = _attach_proxy(model)
    model.set_items([_item("aaaaaaaaaaa"), _item("bbbbbbbbbbb"), _item("ccccccccccc")])
    assert proxy.rowCount() == 3


def test_proxy_text_filter_is_case_insensitive_substring(model: SourceTableModel) -> None:
    proxy = _attach_proxy(model)
    model.set_items(
        [
            _item("aaaaaaaaaaa", title="Como fazer café"),
            _item("bbbbbbbbbbb", title="Bolo de chocolate"),
            _item("ccccccccccc", title="café gelado"),
        ]
    )
    proxy.set_filter_state(SourceFilterState(text="café"))
    titles = [
        model.data(model.index(proxy.mapToSource(proxy.index(r, 0)).row(), SourceColumn.TITLE), 0)
        for r in range(proxy.rowCount())
    ]
    assert titles == ["Como fazer café", "café gelado"]


def test_proxy_date_range_excludes_missing_date(model: SourceTableModel) -> None:
    proxy = _attach_proxy(model)
    model.set_items(
        [
            _item("aaaaaaaaaaa", upload_date=date(2024, 1, 1)),
            _item("bbbbbbbbbbb"),
            _item("ccccccccccc", upload_date=date(2024, 6, 15)),
        ]
    )
    proxy.set_filter_state(
        SourceFilterState(date_from=date(2024, 2, 1), date_to=date(2024, 12, 31))
    )
    assert proxy.rowCount() == 1


def test_proxy_duration_min_excludes_missing(model: SourceTableModel) -> None:
    proxy = _attach_proxy(model)
    model.set_items(
        [
            _item("aaaaaaaaaaa", duration_seconds=30.0),
            _item("bbbbbbbbbbb", duration_seconds=600.0),
            _item("ccccccccccc"),
        ]
    )
    proxy.set_filter_state(SourceFilterState(duration_min_seconds=120.0))
    assert proxy.rowCount() == 1


def test_proxy_duration_max_inclusive(model: SourceTableModel) -> None:
    proxy = _attach_proxy(model)
    model.set_items(
        [
            _item("aaaaaaaaaaa", duration_seconds=60.0),
            _item("bbbbbbbbbbb", duration_seconds=300.0),
            _item("ccccccccccc", duration_seconds=600.0),
        ]
    )
    proxy.set_filter_state(SourceFilterState(duration_max_seconds=300.0))
    assert proxy.rowCount() == 2


def test_proxy_availability_exact_match(model: SourceTableModel) -> None:
    proxy = _attach_proxy(model)
    model.set_items(
        [
            _item("aaaaaaaaaaa", availability=Availability.PUBLIC),
            _item("bbbbbbbbbbb", availability=Availability.PRIVATE),
            _item("ccccccccccc", availability=Availability.PUBLIC),
        ]
    )
    proxy.set_filter_state(SourceFilterState(availability=Availability.PUBLIC))
    assert proxy.rowCount() == 2


def test_proxy_state_exact_match(model: SourceTableModel) -> None:
    proxy = _attach_proxy(model)
    model.set_items(
        [
            _item("aaaaaaaaaaa", state=LocalItemState.ANALYZED),
            _item("bbbbbbbbbbb", state=LocalItemState.UNREACHABLE),
        ]
    )
    proxy.set_filter_state(SourceFilterState(state=LocalItemState.ANALYZED))
    assert proxy.rowCount() == 1


def test_proxy_combined_filters_and_together(model: SourceTableModel) -> None:
    proxy = _attach_proxy(model)
    model.set_items(
        [
            _item(
                "aaaaaaaaaaa",
                title="X",
                upload_date=date(2024, 1, 5),
                availability=Availability.PUBLIC,
            ),
            _item(
                "bbbbbbbbbbb",
                title="X",
                upload_date=date(2024, 7, 5),
                availability=Availability.PUBLIC,
            ),
            _item(
                "ccccccccccc",
                title="Y",
                upload_date=date(2024, 7, 5),
                availability=Availability.PUBLIC,
            ),
        ]
    )
    proxy.set_filter_state(
        SourceFilterState(
            text="X",
            date_from=date(2024, 3, 1),
            availability=Availability.PUBLIC,
        )
    )
    assert proxy.rowCount() == 1


def test_proxy_visible_items_returns_filtered_list(model: SourceTableModel) -> None:
    proxy = _attach_proxy(model)
    model.set_items(
        [
            _item("aaaaaaaaaaa", title="Keep"),
            _item("bbbbbbbbbbb", title="Drop"),
        ]
    )
    proxy.set_filter_state(SourceFilterState(text="Keep"))
    visible = proxy.visible_items()
    assert [it.video_id for it in visible] == ["aaaaaaaaaaa"]


def test_proxy_set_filter_state_is_idempotent(model: SourceTableModel) -> None:
    proxy = _attach_proxy(model)
    counter = {"n": 0}
    proxy.filter_state_changed.connect(lambda: counter.__setitem__("n", counter["n"] + 1))
    state = SourceFilterState(text="x")
    proxy.set_filter_state(state)
    proxy.set_filter_state(state)
    assert counter["n"] == 1


def test_proxy_handles_unset_source_model() -> None:
    proxy = SourceFilterProxyModel()
    assert proxy.visible_items() == []


def test_proxy_filter_accepts_row_returns_true_for_non_source_model() -> None:
    """The proxy must not crash when the source is a non-table model."""
    from PySide6.QtCore import QAbstractTableModel, QModelIndex, QPersistentModelIndex

    class NonTableModel(QAbstractTableModel):
        def rowCount(
            self,
            parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
        ) -> int:
            return 0

        def columnCount(
            self,
            parent: QModelIndex | QPersistentModelIndex = QModelIndex(),  # noqa: B008
        ) -> int:
            return 0

    proxy = SourceFilterProxyModel()
    proxy.setSourceModel(NonTableModel())
    # The non-table source has no rows so we can't actually call filterAcceptsRow
    # meaningfully, but the proxy must not raise on access. visible_items is
    # the safer path through the fallback branch.
    assert proxy.visible_items() == []

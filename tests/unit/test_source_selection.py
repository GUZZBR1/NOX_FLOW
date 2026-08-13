from __future__ import annotations

import pytest

from noxflow.domain.errors import ValidationError
from noxflow.domain.selection import SelectionModel


def test_toggle_adds_then_removes() -> None:
    s = SelectionModel()
    assert s.toggle("a") is True
    assert s.is_selected("a")
    assert s.total_selected() == 1
    assert s.toggle("a") is False
    assert not s.is_selected("a")
    assert s.total_selected() == 0


def test_set_selected_explicit() -> None:
    s = SelectionModel()
    s.set_selected("a", True)
    s.set_selected("a", True)  # idempotent
    assert s.total_selected() == 1
    s.set_selected("a", False)
    assert s.total_selected() == 0


def test_set_selected_rejects_empty() -> None:
    s = SelectionModel()
    with pytest.raises(ValidationError):
        s.set_selected("", True)
    with pytest.raises(ValidationError):
        s.toggle("")


def test_select_visible_only_affects_visible() -> None:
    s = SelectionModel()
    s.set_selected("hidden", True)
    s.select_visible(["a", "b", "c"])
    assert s.total_selected() == 4
    assert s.is_selected("hidden")
    assert s.is_selected("a")


def test_select_visible_counts_only_newly_added() -> None:
    s = SelectionModel()
    s.set_selected("a", True)
    added = s.select_visible(["a", "b", "c"])
    assert added == 2


def test_select_all_selects_every_known() -> None:
    s = SelectionModel()
    s.select_all(["a", "b", "c"])
    assert s.total_selected() == 3


def test_clear_removes_everything() -> None:
    s = SelectionModel()
    s.select_all(["a", "b", "c"])
    assert s.clear() == 3
    assert s.total_selected() == 0


def test_clear_visible_keeps_hidden_selected() -> None:
    s = SelectionModel()
    s.select_all(["a", "b", "c"])
    removed = s.clear_visible(["a", "b"])
    assert removed == 2
    assert s.is_selected("c")
    assert not s.is_selected("a")


def test_selected_visible_counts_only_visible() -> None:
    s = SelectionModel()
    s.select_all(["a", "b", "c", "d"])
    assert s.selected_visible(["a", "b"]) == 2
    assert s.selected_visible(["c"]) == 1


def test_selected_returns_frozenset_snapshot() -> None:
    s = SelectionModel()
    s.select_all(["a", "b"])
    snap = s.selected()
    assert isinstance(snap, frozenset)
    assert snap == frozenset({"a", "b"})


def test_listener_is_called_on_change() -> None:
    s = SelectionModel()
    calls: list[int] = []
    s.add_listener(lambda: calls.append(s.total_selected()))
    s.toggle("a")
    s.toggle("b")
    s.clear()
    assert calls == [1, 2, 0]


def test_listener_classic_interface() -> None:
    class Listener:
        def __init__(self) -> None:
            self.count = 0

        def selection_changed(self) -> None:
            self.count += 1

    s = SelectionModel()
    listener = Listener()
    s.add_listener(listener)
    s.toggle("a")
    s.clear()
    assert listener.count == 2


def test_remove_listener() -> None:
    s = SelectionModel()
    calls: list[int] = []

    def listener() -> None:
        calls.append(1)

    s.add_listener(listener)
    s.toggle("a")
    s.remove_listener(listener)
    s.toggle("b")
    assert calls == [1]


def test_filter_does_not_affect_selection_set() -> None:
    """Filtering changes visibility, not selection identity."""
    s = SelectionModel()
    s.select_all({"a", "b", "c"})
    # Simulate filter change: keep selection even when items hide.
    visible_after_filter = ["a"]
    assert s.selected_visible(visible_after_filter) == 1
    # Clearing visible deselects only visible items, keeps hidden.
    s.clear_visible(visible_after_filter)
    assert s.total_selected() == 2
    assert s.is_selected("b")
    assert s.is_selected("c")


def test_four_forms_of_selection_complete() -> None:
    """The 4 mass-selection forms operate independently on the same set."""
    s = SelectionModel()
    universe = {"a", "b", "c", "d", "e"}

    # Form 1: select_visible (only subset)
    s.select_visible(["a", "b"])
    assert s.total_selected() == 2

    # Form 2: select_all (entire universe)
    s.select_all(universe)
    assert s.total_selected() == 5

    # Form 3: clear_visible (keeps hidden)
    s.clear_visible(["a", "b"])
    assert s.total_selected() == 3
    assert s.is_selected("c")
    assert not s.is_selected("a")

    # Form 4: clear (everything)
    s.clear()
    assert s.total_selected() == 0


def test_selection_listener_fires_once_per_change_batch() -> None:
    """Listeners are coalesced into a single notification per public call."""
    s = SelectionModel()
    calls = 0

    def on_change() -> None:
        nonlocal calls
        calls += 1

    s.add_listener(on_change)
    s.select_all(["a", "b", "c"])
    assert calls == 1


def test_set_selected_idempotent_does_not_fire_listener() -> None:
    s = SelectionModel()
    calls = 0

    def listener() -> None:
        nonlocal calls
        calls += 1

    s.add_listener(listener)
    s.set_selected("a", True)
    s.set_selected("a", True)
    s.set_selected("a", True)
    assert calls == 1


def test_remove_listener_keeps_other_listeners_alive() -> None:
    s = SelectionModel()
    a_calls = 0
    b_calls = 0

    def a() -> None:
        nonlocal a_calls
        a_calls += 1

    def b() -> None:
        nonlocal b_calls
        b_calls += 1

    s.add_listener(a)
    s.add_listener(b)
    s.toggle("x")
    assert a_calls == 1
    assert b_calls == 1
    s.remove_listener(a)
    s.toggle("y")
    assert a_calls == 1
    assert b_calls == 2


def test_total_selected_zero_on_empty_selection() -> None:
    assert SelectionModel().total_selected() == 0


def test_select_visible_empty_iterable_is_noop() -> None:
    s = SelectionModel()
    added = s.select_visible([])
    assert added == 0
    assert s.total_selected() == 0


def test_clear_visible_empty_iterable_is_noop() -> None:
    s = SelectionModel()
    s.select_all(["a", "b"])
    removed = s.clear_visible([])
    assert removed == 0
    assert s.total_selected() == 2

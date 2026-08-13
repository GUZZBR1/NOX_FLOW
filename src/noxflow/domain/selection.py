"""Selection model for source items.

The selection set is keyed by stable ``video_id`` and is independent of any
view, filter or sort order. Operations preserve identity-based selection,
which means changing filters does NOT lose selections.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Protocol, runtime_checkable

from noxflow.domain.errors import ValidationError


@runtime_checkable
class SelectionListener(Protocol):
    """Observer that can receive selection changes without Qt coupling."""

    def selection_changed(self) -> None: ...


SelectionCallback = SelectionListener | Callable[[], None]


class SelectionModel:
    """In-memory set of selected ``video_id`` values.

    Domain-pure; no Qt. Observable via the small callback contract.
    """

    def __init__(self) -> None:
        self._selected: set[str] = set()
        self._listeners: list[SelectionCallback] = []

    def is_selected(self, video_id: str) -> bool:
        if not isinstance(video_id, str) or not video_id:
            raise ValidationError("video_id inválido")
        return video_id in self._selected

    def total_selected(self) -> int:
        return len(self._selected)

    def toggle(self, video_id: str) -> bool:
        """Toggle selection of a single item. Returns new state."""
        if not isinstance(video_id, str) or not video_id:
            raise ValidationError("video_id inválido")
        if video_id in self._selected:
            self._selected.remove(video_id)
            new_state = False
        else:
            self._selected.add(video_id)
            new_state = True
        self._notify_changed()
        return new_state

    def set_selected(self, video_id: str, value: bool) -> bool:
        """Set selection of a single item explicitly. Returns new state."""
        if not isinstance(video_id, str) or not video_id:
            raise ValidationError("video_id inválido")
        if value:
            new_state = True
            if video_id in self._selected:
                return new_state
            self._selected.add(video_id)
        else:
            new_state = False
            if video_id not in self._selected:
                return new_state
            self._selected.discard(video_id)
        self._notify_changed()
        return new_state

    def select_visible(self, visible_ids: Iterable[str]) -> int:
        """Select every currently visible id. Returns how many were newly selected."""
        added = 0
        for video_id in visible_ids:
            if not isinstance(video_id, str) or not video_id:
                raise ValidationError("video_id inválido")
            if video_id not in self._selected:
                self._selected.add(video_id)
                added += 1
        if added:
            self._notify_changed()
        return added

    def select_all(self, all_ids: Iterable[str]) -> int:
        """Select every known id in the source. Returns how many were newly selected."""
        return self.select_visible(all_ids)

    def clear(self) -> int:
        """Remove every selection. Returns how many were removed."""
        removed = len(self._selected)
        if removed:
            self._selected.clear()
            self._notify_changed()
        return removed

    def clear_visible(self, visible_ids: Iterable[str]) -> int:
        """Deselect only the visible ids. Returns how many were removed.

        Selections of items hidden by the current filter are preserved.
        """
        removed = 0
        for video_id in visible_ids:
            if not isinstance(video_id, str) or not video_id:
                raise ValidationError("video_id inválido")
            if video_id in self._selected:
                self._selected.remove(video_id)
                removed += 1
        if removed:
            self._notify_changed()
        return removed

    def selected_visible(self, visible_ids: Iterable[str]) -> int:
        count = 0
        for video_id in visible_ids:
            if not isinstance(video_id, str) or not video_id:
                raise ValidationError("video_id inválido")
            if video_id in self._selected:
                count += 1
        return count

    def selected(self) -> frozenset[str]:
        return frozenset(self._selected)

    def add_listener(self, listener: SelectionCallback) -> None:
        self._listeners.append(listener)

    def remove_listener(self, listener: SelectionCallback) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    def _notify_changed(self) -> None:
        for listener in self._listeners:
            if isinstance(listener, SelectionListener):
                listener.selection_changed()
            else:
                listener()

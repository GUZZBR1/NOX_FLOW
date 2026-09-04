"""A small child widget pinned to a corner/edge of its parent, floating over content.

Used for the always-visible navigation pills: they are not part of any
layout, so nothing reserves space for them and the page content behind
them can be partially covered, matching the floating reference design.
"""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QEvent, QObject, QTimer
from PySide6.QtWidgets import QFrame, QWidget

Anchor = Callable[[QFrame, QWidget, int], None]


def anchor_top_left(widget: QFrame, parent: QWidget, margin: int) -> None:
    widget.move(margin, margin)


def anchor_top_right(widget: QFrame, parent: QWidget, margin: int) -> None:
    widget.move(parent.width() - widget.width() - margin, margin)


class FloatingPanel(QFrame):
    """A QFrame that keeps itself pinned to an anchor point of its parent."""

    def __init__(self, parent: QWidget, anchor: Anchor, margin: int = 14) -> None:
        super().__init__(parent)
        self._anchor = anchor
        self._margin = margin
        parent.installEventFilter(self)
        self.raise_()
        QTimer.singleShot(0, self.reposition)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if watched is self.parent() and event.type() == QEvent.Type.Resize:
            self.reposition()
        return False

    def reposition(self) -> None:
        self.adjustSize()
        parent = self.parent()
        if isinstance(parent, QWidget):
            self._anchor(self, parent, self._margin)

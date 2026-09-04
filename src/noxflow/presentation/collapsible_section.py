"""Reusable collapsed-by-default accordion section for the NoxFlow presentation layer."""

from __future__ import annotations

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import QSizePolicy, QToolButton, QVBoxLayout, QWidget

from noxflow.presentation.theme import icon as themed_icon

_COLLAPSED_ICON = "ri.arrow-right-s-line"
_EXPANDED_ICON = "ri.arrow-down-s-line"


class CollapsibleSection(QWidget):
    """A checkable header that shows/hides a content widget beneath it.

    Starts collapsed by default. The header icon alternates between a
    right-pointing arrow (collapsed) and a down-pointing arrow (expanded).
    """

    def __init__(
        self,
        title: str,
        content: QWidget | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("collapsibleSection")
        # A bare QWidget defaults to an unbounded vertical maximum size, so a
        # parent QVBoxLayout with leftover space (e.g. this panel stretched to
        # fill a tab page) would inflate this section's rectangle far beyond
        # its content, creating a large blank gap beneath the header/content.
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)

        self._toggle_button = QToolButton(self)
        self._toggle_button.setObjectName("collapsibleSectionToggle")
        self._toggle_button.setText(title)
        self._toggle_button.setAccessibleName(title)
        self._toggle_button.setCheckable(True)
        self._toggle_button.setChecked(False)
        self._toggle_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self._toggle_button.setIcon(themed_icon(_COLLAPSED_ICON))
        self._toggle_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._toggle_button.toggled.connect(self._on_toggled)

        self._content_layout = QVBoxLayout()
        self._content_layout.setContentsMargins(0, 0, 0, 0)
        self._content: QWidget | None = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._toggle_button)
        layout.addLayout(self._content_layout)

        if content is not None:
            self.set_content_widget(content)

    def set_content_widget(self, widget: QWidget) -> None:
        """Replace the collapsible body, honoring the current expand/collapse state."""
        if self._content is not None:
            self._content_layout.removeWidget(self._content)
        self._content = widget
        # Reparenting (addWidget) hides the widget as a side effect, so the
        # visibility must be (re)applied after it joins the layout, not before.
        self._content_layout.addWidget(widget)
        widget.setVisible(self._toggle_button.isChecked())

    def is_expanded(self) -> bool:
        return self._toggle_button.isChecked()

    def set_expanded(self, expanded: bool) -> None:
        self._toggle_button.setChecked(expanded)

    @Slot(bool)
    def _on_toggled(self, checked: bool) -> None:
        self._toggle_button.setIcon(themed_icon(_EXPANDED_ICON if checked else _COLLAPSED_ICON))
        if self._content is not None:
            self._content.setVisible(checked)

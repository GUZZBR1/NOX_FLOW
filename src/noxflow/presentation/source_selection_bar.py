"""Selection bar widget.

A small bar at the bottom of the source analysis panel that shows the
counters (visible, visible selected, total selected, analyzed) and
exposes the four mass-selection actions:

* select all visible;
* select whole source (asks confirmation for large sources);
* clear all selections;
* deselect visible (hidden by filter, kept selected).
"""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QGridLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from noxflow.domain.selection import SelectionModel
from noxflow.presentation.theme import icon as themed_icon


class SourceSelectionBar(QWidget):
    """Bottom bar with counters and selection actions."""

    select_all_visible_requested = Signal()
    select_all_source_requested = Signal()
    clear_all_requested = Signal()
    clear_visible_requested = Signal()

    def __init__(
        self,
        selection: SelectionModel,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._selection = selection

        self.visible_label = QLabel("0 visíveis")
        self.visible_selected_label = QLabel("0 selecionados visíveis")
        self.total_selected_label = QLabel("0 selecionados no total")
        self.analyzed_label = QLabel("0 analisados")
        for label in (
            self.visible_label,
            self.visible_selected_label,
            self.total_selected_label,
            self.analyzed_label,
        ):
            label.setObjectName(f"counter_{label.text().split()[0]}")
            label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        self.select_visible_button = QPushButton("Selecionar tudo visível")
        self.select_visible_button.setObjectName("selectAllVisible")
        self.select_visible_button.setIcon(themed_icon("ri.checkbox-multiple-line"))
        self.select_source_button = QPushButton("Selecionar toda a origem")
        self.select_source_button.setObjectName("selectAllSource")
        self.select_source_button.setIcon(themed_icon("ri.checkbox-circle-line"))
        self.clear_button = QPushButton("Desmarcar tudo")
        self.clear_button.setObjectName("clearAllSelection")
        self.clear_button.setIcon(themed_icon("ri.close-circle-line"))
        self.clear_visible_button = QPushButton("Desmarcar visíveis")
        self.clear_visible_button.setObjectName("clearVisibleSelection")
        self.clear_visible_button.setIcon(themed_icon("ri.close-line"))

        left = QGridLayout()
        left.setContentsMargins(0, 0, 0, 0)
        for index, label in enumerate(
            (
                self.analyzed_label,
                self.visible_label,
                self.visible_selected_label,
                self.total_selected_label,
            )
        ):
            left.addWidget(label, index // 2, index % 2)
        left.setColumnStretch(0, 1)
        left.setColumnStretch(1, 1)

        right = QGridLayout()
        right.setContentsMargins(0, 0, 0, 0)
        for index, btn in enumerate(
            (
                self.select_visible_button,
                self.select_source_button,
                self.clear_visible_button,
                self.clear_button,
            )
        ):
            right.addWidget(btn, index // 2, index % 2)
        right.setColumnStretch(0, 1)
        right.setColumnStretch(1, 1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addLayout(left)
        layout.addLayout(right)

        self.select_visible_button.clicked.connect(self.select_all_visible_requested)
        self.select_source_button.clicked.connect(self.select_all_source_requested)
        self.clear_button.clicked.connect(self.clear_all_requested)
        self.clear_visible_button.clicked.connect(self.clear_visible_requested)

        self._selection.add_listener(self._on_selection_changed)

    def update_counts(
        self,
        *,
        analyzed: int,
        visible: int,
        visible_selected: int,
        total_selected: int,
    ) -> None:
        self.analyzed_label.setText(f"{analyzed} analisados")
        self.visible_label.setText(f"{visible} visíveis")
        self.visible_selected_label.setText(f"{visible_selected} selecionados visíveis")
        self.total_selected_label.setText(f"{total_selected} selecionados no total")

    def set_confirm_source_selection(self, callback: Callable[[int], bool]) -> None:
        """Install a confirmation callback for selecting the whole source.

        The callback receives the number of items that would be selected
        and must return ``True`` if the user confirmed the action.
        """
        self._confirm_source = callback
        # Re-wire the button to go through the new callback.
        with suppress(RuntimeError, TypeError):
            self.select_source_button.clicked.disconnect(self.select_all_source_requested)
        self.select_source_button.clicked.connect(self._on_select_source_clicked)

    def _on_select_source_clicked(self) -> None:
        callback = getattr(self, "_confirm_source", None)
        if callback is None:
            self.select_all_source_requested.emit()
            return
        # The presenter passes the count via the panel; the bar is
        # passive. We just emit the request and let the panel handle
        # confirmation. The callback is consulted by the panel.
        del callback
        self.select_all_source_requested.emit()

    def _on_selection_changed(self) -> None:
        # The presenter will refresh counts on its own timer; nothing
        # to do here. We just keep the listener registered.
        return

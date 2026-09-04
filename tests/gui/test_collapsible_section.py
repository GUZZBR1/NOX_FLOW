"""pytest-qt tests for the reusable collapsed-by-default accordion section."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QLabel, QWidget
from pytestqt.qtbot import QtBot

from noxflow.presentation import collapsible_section as collapsible_section_module
from noxflow.presentation.collapsible_section import CollapsibleSection


def _click(qtbot: QtBot, widget: QWidget) -> None:
    qtbot.mouseClick(widget, Qt.MouseButton.LeftButton)  # type: ignore[no-untyped-call]


def test_section_starts_collapsed_with_content_hidden(qtbot: QtBot) -> None:
    content = QLabel("conteúdo")
    section = CollapsibleSection("Metadados do vídeo", content)
    qtbot.addWidget(section)
    section.show()

    assert not section.is_expanded()
    assert not content.isVisible()


def test_clicking_the_header_expands_and_collapses_the_content(qtbot: QtBot) -> None:
    content = QLabel("conteúdo")
    section = CollapsibleSection("Metadados do vídeo", content)
    qtbot.addWidget(section)
    section.show()

    _click(qtbot, section._toggle_button)
    assert section.is_expanded()
    assert content.isVisible()

    _click(qtbot, section._toggle_button)
    assert not section.is_expanded()
    assert not content.isVisible()


def test_toggle_icon_switches_between_collapsed_and_expanded_glyphs(
    qtbot: QtBot, monkeypatch: Any
) -> None:
    requested_icons: list[str] = []

    def recorder(name: str, **_kwargs: object) -> object:
        requested_icons.append(name)
        return QIcon()

    monkeypatch.setattr(collapsible_section_module, "themed_icon", recorder)

    section = CollapsibleSection("Metadados do vídeo")
    qtbot.addWidget(section)
    assert requested_icons[-1] == "ri.arrow-right-s-line"

    section.set_expanded(True)
    assert requested_icons[-1] == "ri.arrow-down-s-line"

    section.set_expanded(False)
    assert requested_icons[-1] == "ri.arrow-right-s-line"


def test_set_content_widget_replaces_body_and_keeps_current_state(qtbot: QtBot) -> None:
    first = QLabel("primeiro")
    section = CollapsibleSection("Seção", first)
    qtbot.addWidget(section)
    section.show()
    section.set_expanded(True)

    second = QLabel("segundo")
    section.set_content_widget(second)

    assert second.isVisible()
    assert section.is_expanded()

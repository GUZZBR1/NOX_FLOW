"""Production page: Link / Processo / Download behind an always-visible rail."""

from __future__ import annotations

from PySide6.QtCore import QSize
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from noxflow.presentation.theme import icon as themed_icon

_SECTIONS: tuple[tuple[str, str, str], ...] = (
    ("link", "ri.link", "Link"),
    ("processo", "ri.file-list-3-line", "Processo"),
    ("download", "ri.download-2-line", "Download"),
)


class _CurrentOnlyStack(QStackedWidget):
    """A QStackedWidget sized after its current page only.

    The default implementation reports the largest minimum size across
    *every* page, hidden ones included, so the busy Download queue would
    force Link and Processo to demand that same width even while neither
    is showing it. Each section keeps sizing independently instead, matching
    how these three screens behaved before they shared a rail.
    """

    def minimumSizeHint(self) -> QSize:
        current = self.currentWidget()
        return super().minimumSizeHint() if current is None else current.minimumSizeHint()

    def sizeHint(self) -> QSize:
        current = self.currentWidget()
        return super().sizeHint() if current is None else current.sizeHint()


class ProductionPage(QWidget):
    """Host the Link, Processo and Download sub-screens behind an icon rail.

    The rail stays visible at all times; it is not a toggled overlay. Each
    sub-screen is an existing, self-contained widget reparented as-is, so
    this class only owns navigation between them.
    """

    def __init__(
        self,
        link_view: QWidget,
        process_view: QWidget,
        download_view: QWidget,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("productionPage")

        self.stack = _CurrentOnlyStack()
        self.stack.setObjectName("productionStack")
        views: dict[str, QWidget] = {
            "link": link_view,
            "processo": process_view,
            "download": download_view,
        }
        self._indexes: dict[str, int] = {
            name: self.stack.addWidget(widget) for name, widget in views.items()
        }

        rail = QFrame()
        rail.setObjectName("productionRail")
        rail.setFixedWidth(48)
        rail_layout = QVBoxLayout(rail)
        rail_layout.setContentsMargins(4, 12, 4, 12)
        rail_layout.setSpacing(4)

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, QPushButton] = {}
        for name, icon_name, label in _SECTIONS:
            button = QPushButton()
            button.setObjectName(f"productionRail{label}")
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.setCheckable(True)
            button.setProperty("railButton", True)
            button.setIcon(themed_icon(icon_name))
            button.setIconSize(QSize(18, 18))
            button.setFixedSize(36, 36)
            button.clicked.connect(lambda _checked=False, target=name: self.show_section(target))
            self._group.addButton(button)
            self._buttons[name] = button
            rail_layout.addWidget(button)
        rail_layout.addStretch(1)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.stack, 1)
        layout.addWidget(rail)

        self.show_section("link")

    def show_section(self, name: str) -> None:
        index = self._indexes.get(name)
        if index is None:
            return
        self.stack.setCurrentIndex(index)
        self.stack.updateGeometry()
        button = self._buttons.get(name)
        if button is not None:
            button.setChecked(True)

    def current_section(self) -> str:
        for name, index in self._indexes.items():
            if index == self.stack.currentIndex():
                return name
        return ""

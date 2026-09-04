"""Production page: Link / Processo / Download behind an always-visible rail."""

from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from noxflow.presentation.theme import ACCENT_TEXT
from noxflow.presentation.theme import icon as themed_icon

_RAIL_WIDTH = 84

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
    """Own the Link/Processo/Download stack and its status-track rail.

    ``.stack`` and ``.rail`` are built here but deliberately left out of any
    layout of this widget's own: MainWindow places ``.rail`` as a sibling of
    the scroll area that wraps ``.stack``, not inside it, so the rail sits
    outside the scrolling region entirely. A rail nested inside the scrolled
    content would still travel with it whenever that content needs to
    scroll; as a sibling of the scroll area it cannot be affected by that
    scrolling at all, and it keeps its own reserved column so it can never
    overlap the content either.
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

        self.rail = QFrame(self)
        self.rail.setObjectName("productionRail")
        self.rail.setFixedWidth(_RAIL_WIDTH)
        rail_layout = QVBoxLayout(self.rail)
        rail_layout.setContentsMargins(0, 0, 0, 0)
        rail_layout.setSpacing(0)
        rail_layout.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        rail_layout.addStretch(1)

        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, QPushButton] = {}
        for index, (name, icon_name, label) in enumerate(_SECTIONS):
            if index > 0:
                line = QFrame()
                line.setObjectName("productionRailLine")
                line.setFixedSize(2, 32)
                rail_layout.addWidget(line, alignment=Qt.AlignmentFlag.AlignHCenter)
            button = QPushButton()
            button.setObjectName(f"productionRail{label}")
            button.setAccessibleName(label)
            button.setToolTip(label)
            button.setCheckable(True)
            button.setProperty("trackButton", True)
            inactive_icon = themed_icon(icon_name)
            active_icon = themed_icon(icon_name, color=ACCENT_TEXT)
            button.setIcon(inactive_icon)
            button.setIconSize(QSize(18, 18))
            button.setFixedSize(44, 44)
            button.toggled.connect(
                lambda checked, b=button, on=active_icon, off=inactive_icon: b.setIcon(
                    on if checked else off
                )
            )
            button.clicked.connect(lambda _checked=False, target=name: self.show_section(target))
            self._group.addButton(button)
            self._buttons[name] = button
            rail_layout.addWidget(button)
        rail_layout.addStretch(1)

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

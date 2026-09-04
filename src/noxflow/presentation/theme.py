"""Central visual tokens and stylesheet for the NoxFlow desktop shell."""

from __future__ import annotations

from typing import cast

import qtawesome as qta
from PySide6.QtGui import QColor, QIcon
from PySide6.QtWidgets import QApplication

# Every translucent token below uses #AARRGGBB (not CSS rgba(...,float)) so the
# same string is valid both inside QSS rules and when passed straight into
# QColor(...) from Python (the custom-painted queue card delegate does this;
# QColor cannot parse a CSS-style rgba() string with a 0-1 alpha).
BACKGROUND = "#010708"
SURFACE = "#0fffffff"
SURFACE_RAISED = "#1affffff"
# Near-opaque (94%) rather than translucent: the main nav pill sits fixed
# over scrolling content, so anything less than solid lets scrolled text
# show through it. A sliver of transparency is kept only as a glass hint.
NAV_SOLID_BG = "#f0010708"
BORDER = "#1fffffff"
BORDER_STRONG = "#2effffff"
TEXT = "#ffffff"
TEXT_MUTED = "#99ffffff"
DISABLED_BACKGROUND = "#0affffff"
DISABLED_BORDER = "#14ffffff"
DISABLED_TEXT = "#4dffffff"
ACCENT = "#5dcaa5"
ACCENT_HOVER = "#7ad9bb"
ACCENT_TEXT = "#9fe1cb"
ACCENT_SOFT = "#2e5dcaa5"
ACCENT_SOFT_BORDER = "#595dcaa5"
ACCENT_SOFT_STRONG = "#1f5dcaa5"
SUCCESS = "#42c77a"
WARNING = "#f4b942"
ERROR = "#ff667a"
ICON_COLOR = "#bfffffff"
ICON_COLOR_ON_ACCENT = ACCENT_TEXT
INPUT_BG = "#40000000"
NAV_ACTIVE_BG = "#24ffffff"
TRACK_LINE = "#2effffff"
TRACK_BG = "#0fffffff"
TRACK_BORDER = "#40ffffff"

# Dark-teal-glass background: a radial glow anchored near the top-right
# corner, fading through deep teal into near-black.
_BACKGROUND_GRADIENT = (
    "qradialgradient(cx:0.85, cy:0.15, radius:1.3, fx:0.85, fy:0.15,"
    " stop:0 #1f5c63, stop:0.35 #0d2f35, stop:0.7 #06181c, stop:1 #010708)"
)


def icon(
    name: str,
    *,
    on_accent: bool = False,
    on_danger: bool = False,
    color: str | None = None,
) -> QIcon:
    """Return a themed outline icon (Remix Icon set) for buttons and nav items."""

    if color is not None:
        chosen = color
    elif on_accent:
        chosen = ICON_COLOR_ON_ACCENT
    elif on_danger:
        chosen = ERROR
    else:
        chosen = ICON_COLOR
    return cast(QIcon, qta.icon(name, color=chosen))


def apply_product_theme(app: QApplication) -> None:
    """Apply the single M7 palette/QSS contract to the application."""

    app.setStyleSheet(_STYLESHEET)


def state_color(name: str) -> QColor:
    """Return an accessible foreground color for a semantic state."""

    normalized = name.lower()
    if normalized in {"completed", "approved", "success", "skipped_duplicate"}:
        return QColor(SUCCESS)
    if normalized in {"failed", "error", "cancelled", "unavailable", "unreachable"}:
        return QColor(ERROR)
    if normalized in {"warning", "retry_wait", "recovering", "interrupted", "paused"}:
        return QColor(WARNING)
    return QColor(TEXT)


_STYLESHEET = f"""
QWidget {{
    color: {TEXT};
    font-size: 13px;
    font-family: "Segoe UI", "Inter", sans-serif;
}}
QMainWindow {{ background: {_BACKGROUND_GRADIENT}; }}
QDialog {{ background: {BACKGROUND}; }}
QScrollArea {{ background: transparent; border: 0; }}
QScrollArea > QWidget > QWidget {{ background: transparent; }}
QLabel#applicationTitle {{ font-size: 20px; font-weight: 500; }}
QLabel[role="pageTitle"] {{ font-size: 26px; font-weight: 500; }}
QLabel[role="muted"] {{ color: {TEXT_MUTED}; }}
QLabel[role="sectionLabel"] {{
    color: {TEXT_MUTED};
    font-size: 11px;
    font-weight: 600;
}}
QLabel[semantic="busy"] {{ color: {ACCENT_HOVER}; }}
QLabel[semantic="success"] {{ color: {SUCCESS}; }}
QLabel[semantic="warning"] {{ color: {WARNING}; }}
QLabel[semantic="error"] {{ color: {ERROR}; }}
QFrame[role="card"] {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 20px;
}}
QFrame#mainNavRail {{
    background: {NAV_SOLID_BG};
    border: 1px solid {BORDER_STRONG};
    border-radius: 24px;
}}
QGroupBox {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 14px;
    font-weight: 600;
    margin-top: 10px;
    padding: 14px 12px 10px 12px;
}}
QGroupBox::title {{
    color: {TEXT};
    subcontrol-origin: margin;
    left: 10px;
    padding: 0 5px;
}}
QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDateEdit, QTableView, QListWidget {{
    background: {INPUT_BG};
    border: 1px solid {BORDER};
    border-radius: 12px;
    padding: 7px 10px;
    selection-background-color: {ACCENT};
}}
QLineEdit:disabled, QComboBox:disabled {{
    background: {DISABLED_BACKGROUND};
    border-color: {DISABLED_BORDER};
    color: {DISABLED_TEXT};
}}
QCheckBox {{ spacing: 8px; padding: 2px 0; }}
QCheckBox::indicator {{
    width: 16px; height: 16px;
    border: 1px solid {BORDER_STRONG};
    border-radius: 5px;
    background: {SURFACE_RAISED};
}}
QCheckBox::indicator:hover {{ border-color: {ACCENT}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}
QCheckBox:disabled {{ color: {DISABLED_TEXT}; }}
QCheckBox::indicator:disabled {{
    background: {DISABLED_BACKGROUND};
    border: 1px solid {DISABLED_BORDER};
}}
QToolButton#collapsibleSectionToggle {{
    background: {SURFACE_RAISED};
    border: 1px solid {BORDER};
    border-radius: 8px;
    padding: 6px 10px;
    font-weight: 600;
    color: {TEXT_MUTED};
}}
QToolButton#collapsibleSectionToggle:hover {{
    border-color: {BORDER_STRONG}; color: {TEXT};
}}
QToolButton#collapsibleSectionToggle:checked {{ color: {TEXT}; }}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus,
QDateEdit:focus, QTableView:focus, QListWidget:focus, QPushButton:focus {{
    border: 1px solid {ACCENT};
}}
QPushButton {{
    background: {SURFACE_RAISED};
    border: 1px solid {BORDER};
    border-radius: 12px;
    padding: 8px 14px;
}}
QPushButton:hover {{ border-color: {BORDER_STRONG}; background: {BORDER}; }}
QPushButton:pressed {{ background: {SURFACE}; }}
QPushButton:disabled {{ color: {DISABLED_TEXT}; background: {DISABLED_BACKGROUND}; }}
QPushButton[primary="true"] {{
    background: {ACCENT_SOFT}; color: {ACCENT_TEXT}; border: 1px solid {ACCENT_SOFT_BORDER};
    font-weight: 500;
}}
QPushButton[primary="true"]:hover {{ background: {ACCENT_SOFT_BORDER}; }}
QPushButton[primary="true"]:disabled {{
    color: {DISABLED_TEXT}; background: {DISABLED_BACKGROUND}; border-color: {DISABLED_BORDER};
}}
QPushButton[danger="true"] {{ color: {ERROR}; }}
QPushButton[danger="true"]:hover {{ border-color: {ERROR}; background: #40ff667a; }}
QPushButton[danger="true"]:disabled {{ color: {DISABLED_TEXT}; border-color: {DISABLED_BORDER}; }}
QFrame#productionRail {{ background: transparent; border: none; }}
QFrame#productionRailLine {{ background: {TRACK_LINE}; border: none; }}
QPushButton[railButton="true"] {{
    padding: 10px;
    border: 1px solid transparent;
    border-radius: 18px;
    background: transparent;
    color: {TEXT_MUTED};
}}
QPushButton[railButton="true"]:hover {{ background: {SURFACE}; }}
QPushButton[railButton="true"]:checked {{
    background: {NAV_ACTIVE_BG};
    border: 1px solid transparent;
}}
QPushButton[trackButton="true"] {{
    border: 2px solid {TRACK_BORDER};
    border-radius: 22px;
    background: {TRACK_BG};
}}
QPushButton[trackButton="true"]:hover {{ border-color: {BORDER_STRONG}; }}
QPushButton[trackButton="true"]:checked {{
    border: 2px solid {ACCENT};
    background: {ACCENT_SOFT_STRONG};
}}
QListView#queueList {{
    background: transparent;
    border: none;
    padding: 0;
}}
QHeaderView::section {{
    background: transparent; color: {TEXT_MUTED}; padding: 8px;
    border: 0; border-bottom: 1px solid {BORDER};
}}
QTableView {{
    gridline-color: {BORDER}; alternate-background-color: {SURFACE_RAISED}; border-radius: 10px;
}}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 12px; top: 4px; }}
QTabBar::tab {{
    background: transparent;
    padding: 8px 16px;
    color: {TEXT_MUTED};
    border-bottom: 2px solid transparent;
}}
QTabBar::tab:hover {{ color: {TEXT}; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; font-weight: 600; }}
QProgressBar {{
    border: 1px solid {BORDER}; border-radius: 6px; text-align: center;
    background: {SURFACE_RAISED};
}}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 5px; }}
QScrollBar:vertical {{ background: transparent; width: 10px; margin: 0; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 0; }}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal {{
    background: {BORDER_STRONG}; border-radius: 5px; min-height: 28px; min-width: 28px;
}}
QScrollBar::handle:vertical:hover, QScrollBar::handle:horizontal:hover {{
    background: {TEXT_MUTED};
}}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QToolTip {{
    background: {SURFACE_RAISED}; color: {TEXT}; border: 1px solid {BORDER};
    border-radius: 6px; padding: 4px 8px;
}}
"""

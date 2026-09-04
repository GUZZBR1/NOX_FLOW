"""Central visual tokens and stylesheet for the NoxFlow desktop shell."""

from __future__ import annotations

from typing import cast

import qtawesome as qta
from PySide6.QtGui import QColor, QIcon
from PySide6.QtWidgets import QApplication

BACKGROUND = "#06070a"
SURFACE = "#0d1017"
SURFACE_RAISED = "#12161f"
BORDER = "rgba(255, 255, 255, 0.07)"
BORDER_STRONG = "rgba(255, 255, 255, 0.14)"
TEXT = "#f5f7fa"
TEXT_MUTED = "#8993a4"
DISABLED_BACKGROUND = "#0a0c11"
DISABLED_BORDER = "rgba(255, 255, 255, 0.05)"
DISABLED_TEXT = "#565f6e"
ACCENT = "#2f7dfa"
ACCENT_HOVER = "#529bff"
ACCENT_SOFT = "rgba(47, 125, 250, 0.14)"
ACCENT_SOFT_BORDER = "rgba(47, 125, 250, 0.35)"
SUCCESS = "#42c77a"
WARNING = "#f4b942"
ERROR = "#ff667a"
ICON_COLOR = "#c7cedb"
ICON_COLOR_ON_ACCENT = "#ffffff"


def icon(name: str, *, on_accent: bool = False, on_danger: bool = False) -> QIcon:
    """Return a themed outline icon (Remix Icon set) for buttons and nav items."""

    if on_accent:
        color = ICON_COLOR_ON_ACCENT
    elif on_danger:
        color = ERROR
    else:
        color = ICON_COLOR
    return cast(QIcon, qta.icon(name, color=color))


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
QMainWindow, QDialog {{ background: {BACKGROUND}; }}
QScrollArea {{ background: {BACKGROUND}; border: 0; }}
QScrollArea > QWidget > QWidget {{ background: {BACKGROUND}; }}
QLabel#applicationTitle {{ font-size: 20px; font-weight: 600; }}
QLabel[role="pageTitle"] {{ font-size: 26px; font-weight: 600; }}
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
    border-radius: 16px;
}}
QFrame#sideNavigation {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 0px;
    border-top: none;
    border-bottom: none;
    border-left: none;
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
    background: {SURFACE_RAISED};
    border: 1px solid {BORDER};
    border-radius: 10px;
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
    border-radius: 10px;
    padding: 8px 14px;
}}
QPushButton:hover {{ border-color: {BORDER_STRONG}; background: #161b26; }}
QPushButton:pressed {{ background: {SURFACE}; }}
QPushButton:disabled {{ color: #687587; background: {SURFACE}; }}
QPushButton[primary="true"] {{
    background: {ACCENT}; color: white; border-color: {ACCENT}; font-weight: 600;
}}
QPushButton[primary="true"]:hover {{ background: {ACCENT_HOVER}; border-color: {ACCENT_HOVER}; }}
QPushButton[primary="true"]:disabled {{
    color: {DISABLED_TEXT}; background: {DISABLED_BACKGROUND}; border-color: {DISABLED_BORDER};
}}
QPushButton[danger="true"] {{ color: {ERROR}; }}
QPushButton[danger="true"]:hover {{ border-color: {ERROR}; background: #28151b; }}
QPushButton[danger="true"]:disabled {{ color: {DISABLED_TEXT}; border-color: {DISABLED_BORDER}; }}
QPushButton[nav="true"] {{
    text-align: left;
    padding: 10px 12px;
    border: 1px solid transparent;
    border-radius: 10px;
    background: transparent;
    color: {TEXT_MUTED};
    font-weight: 500;
}}
QPushButton[nav="true"]:hover {{ background: {SURFACE_RAISED}; color: {TEXT}; }}
QPushButton[nav="true"]:checked {{
    background: {ACCENT_SOFT};
    border: 1px solid {ACCENT_SOFT_BORDER};
    color: {TEXT};
    font-weight: 600;
}}
QFrame#productionRail {{
    background: {SURFACE_RAISED};
    border: 1px solid {BORDER};
    border-top: none;
    border-bottom: none;
    border-right: none;
}}
QPushButton[railButton="true"] {{
    padding: 10px;
    border: 1px solid transparent;
    border-radius: 10px;
    background: transparent;
    color: {TEXT_MUTED};
}}
QPushButton[railButton="true"]:hover {{ background: {SURFACE}; color: {TEXT}; }}
QPushButton[railButton="true"]:checked {{
    background: {ACCENT_SOFT};
    border: 1px solid {ACCENT_SOFT_BORDER};
    color: {ACCENT_HOVER};
}}
QListView#queueList {{
    background: transparent;
    border: none;
    padding: 0;
}}
QHeaderView::section {{
    background: {SURFACE}; color: {TEXT_MUTED}; padding: 8px;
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

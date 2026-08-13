"""Central visual tokens and stylesheet for the NoxFlow desktop shell."""

from __future__ import annotations

from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

BACKGROUND = "#080b10"
SURFACE = "#10151d"
SURFACE_RAISED = "#151c26"
BORDER = "#263140"
TEXT = "#f4f7fb"
TEXT_MUTED = "#9eabba"
ACCENT = "#1687ff"
ACCENT_HOVER = "#3b9aff"
SUCCESS = "#42c77a"
WARNING = "#f4b942"
ERROR = "#ff667a"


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
    background: {BACKGROUND};
    color: {TEXT};
    font-size: 13px;
}}
QMainWindow, QDialog {{ background: {BACKGROUND}; }}
QLabel#applicationTitle {{ font-size: 24px; font-weight: 700; }}
QLabel[role="pageTitle"] {{ font-size: 22px; font-weight: 700; }}
QLabel[role="muted"] {{ color: {TEXT_MUTED}; }}
QFrame[role="card"] {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 8px;
}}
QLineEdit, QPlainTextEdit, QComboBox, QSpinBox, QDateEdit, QTableView, QListWidget {{
    background: {SURFACE};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 6px;
    selection-background-color: {ACCENT};
}}
QLineEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QSpinBox:focus,
QDateEdit:focus, QTableView:focus, QListWidget:focus, QPushButton:focus {{
    border: 2px solid {ACCENT};
}}
QPushButton {{
    background: {SURFACE_RAISED};
    border: 1px solid {BORDER};
    border-radius: 6px;
    padding: 7px 12px;
}}
QPushButton:hover {{ border-color: {ACCENT_HOVER}; }}
QPushButton:pressed {{ background: {BORDER}; }}
QPushButton:disabled {{ color: #687587; background: {SURFACE}; }}
QPushButton[primary="true"] {{ background: {ACCENT}; color: white; border-color: {ACCENT}; }}
QPushButton[nav="true"] {{ text-align: left; padding: 9px 12px; border-color: transparent; }}
QPushButton[nav="true"]:checked {{ background: #102d4d; border-color: {ACCENT}; }}
QHeaderView::section {{
    background: {SURFACE_RAISED}; color: {TEXT_MUTED}; padding: 6px;
    border: 0; border-bottom: 1px solid {BORDER};
}}
QTableView {{ gridline-color: {BORDER}; alternate-background-color: {SURFACE_RAISED}; }}
QTabWidget::pane {{ border: 1px solid {BORDER}; border-radius: 6px; }}
QTabBar::tab {{ background: {SURFACE}; padding: 8px 14px; color: {TEXT_MUTED}; }}
QTabBar::tab:selected {{ color: {TEXT}; border-bottom: 2px solid {ACCENT}; }}
QProgressBar {{ border: 1px solid {BORDER}; border-radius: 5px; text-align: center; }}
QProgressBar::chunk {{ background: {ACCENT}; border-radius: 4px; }}
QToolTip {{ background: {SURFACE_RAISED}; color: {TEXT}; border: 1px solid {BORDER}; }}
"""

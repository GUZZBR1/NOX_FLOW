"""Shared confirmation step shown before any Job reaches the queue.

Every enqueue action in the product must pass through a review the user can
read and either accept or back out of; nothing enqueues directly from an
analysis or configuration panel. This module owns only the confirmation
surface — building the reviewed lines is the caller's job, and confirming
here never talks to the queue itself.
"""

from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QLabel,
    QVBoxLayout,
    QWidget,
)


def confirm_review(
    parent: QWidget | None,
    lines: list[tuple[str, str]],
    *,
    title: str = "Revisar antes de adicionar à fila",
    intro: str | None = None,
) -> bool:
    """Show exactly what will be queued; return ``True`` only if the user confirms.

    ``lines`` are label/value pairs rendered in order, e.g. ``[("Vídeo",
    "1080p"), ("MP3", "320 kbps")]`` — precisely the choices about to be
    submitted, nothing more.
    """
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    dialog.setMinimumWidth(360)
    layout = QVBoxLayout(dialog)

    if intro:
        intro_label = QLabel(intro)
        intro_label.setWordWrap(True)
        layout.addWidget(intro_label)

    form = QFormLayout()
    for label, value in lines:
        value_label = QLabel(value)
        value_label.setWordWrap(True)
        form.addRow(label, value_label)
    layout.addLayout(form)

    buttons = QDialogButtonBox()
    back_button = buttons.addButton("Voltar", QDialogButtonBox.ButtonRole.RejectRole)
    confirm_button = buttons.addButton("Adicionar à fila", QDialogButtonBox.ButtonRole.AcceptRole)
    confirm_button.setDefault(True)
    confirm_button.setProperty("primary", True)
    back_button.clicked.connect(dialog.reject)
    confirm_button.clicked.connect(dialog.accept)
    layout.addWidget(buttons)

    return dialog.exec() == QDialog.DialogCode.Accepted

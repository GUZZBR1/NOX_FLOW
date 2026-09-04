"""Unified URL entry point for the M7 product flow."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from noxflow.presentation.flow_state import AnalysisFlowSnapshot, FlowPhase
from noxflow.presentation.theme import icon as themed_icon


class HomePage(QWidget):
    """Collect a URL and leave validation/routing to the flow controller."""

    analysis_requested = Signal(str)

    def __init__(
        self,
        dispatch: Callable[[str], bool],
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("homePage")
        self._dispatch = dispatch

        title = QLabel("Baixe o que precisa, sem complicação")
        title.setProperty("role", "pageTitle")
        description = QLabel(
            "Cole uma URL de vídeo, Shorts, playlist ou canal do YouTube para começar."
        )
        description.setProperty("role", "muted")
        description.setWordWrap(True)

        self.url_input = QLineEdit()
        self.url_input.setObjectName("homeUrl")
        self.url_input.setAccessibleName("URL do YouTube")
        self.url_input.setAccessibleDescription(
            "Aceita vídeo, Shorts, playlist e canal do YouTube."
        )
        self.url_input.setPlaceholderText("Cole uma URL do YouTube")
        self.analyze_button = QPushButton("Analisar")
        self.analyze_button.setObjectName("homeAnalyze")
        self.analyze_button.setAccessibleName("Analisar URL")
        self.analyze_button.setProperty("primary", True)
        self.analyze_button.setIcon(themed_icon("ri.search-line", on_accent=True))
        self.status_label = QLabel("Pronto para analisar.")
        self.status_label.setObjectName("homeStatus")
        self.status_label.setProperty("role", "muted")
        self.status_label.setProperty("semantic", "neutral")
        self.status_label.setWordWrap(True)

        entry = QHBoxLayout()
        entry.addWidget(self.url_input, 1)
        entry.addWidget(self.analyze_button)
        card = QFrame()
        card.setProperty("role", "card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(20, 20, 20, 20)
        card_layout.addWidget(QLabel("URL do YouTube"))
        card_layout.addLayout(entry)
        card_layout.addWidget(self.status_label)

        tips = QLabel(
            "O NoxFlow detecta o tipo da URL, mostra somente opções disponíveis e mantém "
            "downloads e processamento fora da interface."
        )
        tips.setWordWrap(True)
        tips.setProperty("role", "muted")

        self._layout = QVBoxLayout(self)
        # Extra top clearance keeps the title out from under the floating
        # top-right nav pill on the Início page (this widget is reused,
        # unchanged, as the Link section inside Produção). The pill is
        # opaque, so any residual overlap would visibly clip text.
        self._layout.setContentsMargins(24, 72, 24, 24)
        self._layout.setSpacing(16)
        self._layout.addWidget(title)
        self._layout.addWidget(description)
        self._layout.addSpacing(12)
        self._layout.addWidget(card)
        self._layout.addWidget(tips)
        self._layout.addStretch(1)

        self.url_input.returnPressed.connect(self.start_analysis)
        self.analyze_button.clicked.connect(self.start_analysis)

    def add_section(self, widget: QWidget) -> None:
        """Insert extra content below the URL card, above the trailing stretch."""
        self._layout.insertWidget(self._layout.count() - 1, widget)

    def focus_url(self) -> None:
        self.url_input.setFocus()
        self.url_input.selectAll()

    def set_busy(self, busy: bool, message: str | None = None) -> None:
        self.url_input.setEnabled(not busy)
        self.analyze_button.setEnabled(not busy)
        if busy:
            self._set_semantic("busy")
        if message is not None:
            self.status_label.setText(message)

    def set_status(self, message: str) -> None:
        self.set_busy(False, message)

    def set_flow_state(self, value: object) -> None:
        """Reflect the controller phase without coupling status text to color."""

        if not isinstance(value, AnalysisFlowSnapshot):
            return
        semantic = {
            FlowPhase.ANALYZING: "busy",
            FlowPhase.CANCELLING: "warning",
            FlowPhase.RECOVERABLE_ERROR: "warning",
            FlowPhase.FINAL_ERROR: "error",
            FlowPhase.CANCELLED: "warning",
            FlowPhase.RESULT: "success",
        }.get(value.phase, "neutral")
        self._set_semantic(semantic)

    def start_analysis(self) -> None:
        raw = self.url_input.text().strip()
        if not raw:
            self.status_label.setText("Informe uma URL do YouTube.")
            self._set_semantic("error")
            self.url_input.setFocus()
            return
        self.analysis_requested.emit(raw)
        if not self._dispatch(raw):
            self.url_input.setFocus()

    def _set_semantic(self, semantic: str) -> None:
        if self.status_label.property("semantic") == semantic:
            return
        self.status_label.setProperty("semantic", semantic)
        style = self.status_label.style()
        if style is not None:
            style.unpolish(self.status_label)
            style.polish(self.status_label)

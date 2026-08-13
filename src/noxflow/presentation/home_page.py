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

from noxflow.domain.source import SourceKind
from noxflow.domain.source_url import classify


class HomePage(QWidget):
    """Classify a supported YouTube URL and dispatch it to the existing use case UI."""

    analysis_requested = Signal(str, object)

    def __init__(
        self,
        dispatch: Callable[[str, SourceKind], None],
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
        self.status_label = QLabel("Pronto para analisar.")
        self.status_label.setObjectName("homeStatus")
        self.status_label.setProperty("role", "muted")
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

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)
        layout.addWidget(title)
        layout.addWidget(description)
        layout.addSpacing(12)
        layout.addWidget(card)
        layout.addWidget(tips)
        layout.addStretch(1)

        self.url_input.returnPressed.connect(self.start_analysis)
        self.analyze_button.clicked.connect(self.start_analysis)

    def focus_url(self) -> None:
        self.url_input.setFocus()
        self.url_input.selectAll()

    def set_busy(self, busy: bool, message: str | None = None) -> None:
        self.url_input.setEnabled(not busy)
        self.analyze_button.setEnabled(not busy)
        if message is not None:
            self.status_label.setText(message)

    def start_analysis(self) -> None:
        raw = self.url_input.text().strip()
        kind = classify(raw)
        if kind is None:
            self.status_label.setText(
                "Essa URL não é reconhecida. Use um vídeo, Shorts, playlist ou canal do YouTube."
            )
            self.url_input.setFocus()
            return
        self.status_label.setText("Análise iniciada. Abrindo Resultados…")
        self.analysis_requested.emit(raw, kind)
        self._dispatch(raw, kind)

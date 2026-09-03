from __future__ import annotations

import logging

from PySide6.QtCore import QObject, Signal, Slot

from noxflow.domain.source import SourceAnalysisState, SourceKind
from noxflow.domain.source_url import SourceUrlError, SourceUrlResolution, resolve
from noxflow.domain.video import VideoAnalysisState, VideoUrlError
from noxflow.presentation.flow_state import (
    AnalysisFlowSnapshot,
    FlowPhase,
    InvalidFlowTransition,
    begin,
    transition,
)
from noxflow.presentation.source_analysis import SourceAnalysisPanel
from noxflow.presentation.video_analysis import VideoAnalysisPanel

_LOG = logging.getLogger(__name__)


class AnalysisFlowController(QObject):
    route_requested = Signal(object)
    state_changed = Signal(object)
    status_changed = Signal(str)
    video_completed = Signal(object)
    shutdown_completed = Signal()

    def __init__(
        self,
        video_panel: VideoAnalysisPanel,
        source_panel: SourceAnalysisPanel | None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._video_panel = video_panel
        self._source_panel = source_panel
        self._snapshot = AnalysisFlowSnapshot()
        self._pending: SourceUrlResolution | None = None
        self._active_kind: SourceKind | None = None
        video_panel.state_changed.connect(self._on_video_state)
        video_panel.analysis_completed.connect(self._on_video_completed)
        video_panel.shutdown_completed.connect(self._on_panel_shutdown)
        video_panel.set_flow_dispatch(self.submit_url)
        if source_panel is not None:
            source_panel.state_changed.connect(self._on_source_state)
            source_panel.shutdown_completed.connect(self._on_panel_shutdown)
            source_panel.set_flow_dispatch(self.submit_url)

    @property
    def snapshot(self) -> AnalysisFlowSnapshot:
        return self._snapshot

    def submit_url(self, raw: str) -> bool:
        active_panel = self._active_panel()
        try:
            resolution = resolve(raw)
        except (SourceUrlError, VideoUrlError):
            self._pending = None
            self._active_kind = None
            self._snapshot = AnalysisFlowSnapshot(
                phase=FlowPhase.FINAL_ERROR,
                request_id=self._snapshot.request_id + 1,
                url=raw.strip() or None,
            )
            self._emit_state("Essa URL não é reconhecida pelo NoxFlow.")
            if active_panel is not None and active_panel.is_busy():
                active_panel.shutdown()
            return False

        if self._active_panel_busy():
            self._pending = resolution
            if self._snapshot.phase is not FlowPhase.CANCELLING:
                self._move(FlowPhase.CANCELLING)
            self.status_changed.emit("Cancelando a análise anterior…")
            panel = self._active_panel()
            if panel is not None and panel.shutdown():
                self._on_panel_shutdown()
            return True

        return self._start(resolution)

    def cancel(self) -> None:
        self._pending = None
        if not self._active_panel_busy():
            return
        self._move(FlowPhase.CANCELLING)
        panel = self._active_panel()
        if panel is not None:
            panel.cancel_analysis()

    def shutdown(self) -> bool:
        self._pending = None
        panels = (self._video_panel, self._source_panel)
        complete = True
        for panel in panels:
            if panel is not None:
                complete = panel.shutdown() and complete
        return complete

    def _start(self, resolution: SourceUrlResolution) -> bool:
        source = resolution.source
        if source.kind is not SourceKind.VIDEO and self._source_panel is None:
            self._snapshot = begin(
                self._snapshot,
                url=source.canonical_url,
                kind=source.kind,
                playlist_context=resolution.playlist_context,
            )
            self._move(FlowPhase.FINAL_ERROR)
            self._emit_state("Análise de playlist/canal indisponível.")
            return False
        self._snapshot = begin(
            self._snapshot,
            url=source.canonical_url,
            kind=source.kind,
            playlist_context=resolution.playlist_context,
        )
        self._active_kind = source.kind
        self.state_changed.emit(self._snapshot)
        self.route_requested.emit(source.kind)
        self._move(FlowPhase.ANALYZING)
        self.status_changed.emit("Análise iniciada. Abrindo Resultados…")
        panel = self._active_panel()
        assert panel is not None
        started = panel.analyze_url(source.canonical_url)
        if not started and self._snapshot.phase is FlowPhase.ANALYZING:
            self._move(FlowPhase.FINAL_ERROR)
            self.status_changed.emit("Não foi possível iniciar a análise.")
        return started

    def _active_panel(self) -> VideoAnalysisPanel | SourceAnalysisPanel | None:
        if self._active_kind is SourceKind.VIDEO:
            return self._video_panel
        return self._source_panel if self._active_kind is not None else None

    def _active_panel_busy(self) -> bool:
        panel = self._active_panel()
        return panel is not None and panel.is_busy()

    def _move(self, phase: FlowPhase, *, partial: bool | None = None) -> None:
        try:
            self._snapshot = transition(
                self._snapshot,
                phase,
                has_partial_result=partial,
            )
        except InvalidFlowTransition:
            _LOG.warning("Transição de análise rejeitada: %s -> %s", self._snapshot.phase, phase)
            return
        self.state_changed.emit(self._snapshot)

    def _emit_state(self, message: str) -> None:
        self.state_changed.emit(self._snapshot)
        self.status_changed.emit(message)

    @Slot(object)
    def _on_video_state(self, state: object) -> None:
        if self._active_kind is not SourceKind.VIDEO:
            return
        if state in {VideoAnalysisState.COMPLETED, VideoAnalysisState.WARNING}:
            self._move(FlowPhase.RESULT)
        elif state is VideoAnalysisState.FAILED:
            self._move(FlowPhase.FINAL_ERROR)
        elif state is VideoAnalysisState.CANCELLED:
            self._move(FlowPhase.CANCELLED)

    @Slot(object)
    def _on_source_state(self, state: object) -> None:
        if self._active_kind not in {SourceKind.PLAYLIST, SourceKind.CHANNEL}:
            return
        if state is SourceAnalysisState.PARTIAL:
            self._move(FlowPhase.PARTIAL, partial=True)
        elif state is SourceAnalysisState.COMPLETED:
            self._move(FlowPhase.RESULT)
        elif state is SourceAnalysisState.RECOVERABLE_ERROR:
            self._move(FlowPhase.RECOVERABLE_ERROR, partial=True)
        elif state is SourceAnalysisState.FATAL_ERROR:
            self._move(FlowPhase.FINAL_ERROR)
        elif state is SourceAnalysisState.CANCELLED_PARTIAL:
            self._move(FlowPhase.CANCELLED, partial=True)

    @Slot(object)
    def _on_video_completed(self, value: object) -> None:
        if self._active_kind is SourceKind.VIDEO and self._snapshot.phase is FlowPhase.RESULT:
            self.video_completed.emit(value)

    @Slot()
    def _on_panel_shutdown(self) -> None:
        pending = self._pending
        if pending is not None:
            self._pending = None
            self._start(pending)
            return
        self.shutdown_completed.emit()

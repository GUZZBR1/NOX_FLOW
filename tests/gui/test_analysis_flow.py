from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast

from PySide6.QtCore import QObject, Signal

from noxflow.domain.source import SourceAnalysisState, SourceKind
from noxflow.domain.video import VideoAnalysisState
from noxflow.presentation.analysis_flow import AnalysisFlowController
from noxflow.presentation.flow_state import FlowPhase
from noxflow.presentation.source_analysis import SourceAnalysisPanel
from noxflow.presentation.video_analysis import VideoAnalysisPanel


class FakePanel(QObject):
    state_changed = Signal(object)
    analysis_completed = Signal(object)
    shutdown_completed = Signal()

    def __init__(self, analyzing_state: object, cancelled_state: object) -> None:
        super().__init__()
        self.analyzing_state = analyzing_state
        self.cancelled_state = cancelled_state
        self.busy = False
        self.urls: list[str] = []
        self.dispatch: Callable[[str], bool] | None = None
        self.defer_shutdown = False

    def set_flow_dispatch(self, dispatch: Callable[[str], bool]) -> None:
        self.dispatch = dispatch

    def analyze_url(self, url: str) -> bool:
        self.urls.append(url)
        self.busy = True
        self.state_changed.emit(self.analyzing_state)
        return True

    def is_busy(self) -> bool:
        return self.busy

    def cancel_analysis(self) -> None:
        self.busy = False
        self.state_changed.emit(self.cancelled_state)
        self.shutdown_completed.emit()

    def shutdown(self) -> bool:
        if not self.busy:
            return True
        if self.defer_shutdown:
            return False
        self.cancel_analysis()
        return False

    def finish_shutdown(self) -> None:
        self.busy = False
        self.state_changed.emit(self.cancelled_state)
        self.shutdown_completed.emit()


def controller() -> tuple[AnalysisFlowController, FakePanel, FakePanel]:
    video = FakePanel(VideoAnalysisState.ANALYZING, VideoAnalysisState.CANCELLED)
    source = FakePanel(SourceAnalysisState.ANALYZING, SourceAnalysisState.CANCELLED_PARTIAL)
    value = AnalysisFlowController(
        cast(VideoAnalysisPanel, cast(Any, video)),
        cast(SourceAnalysisPanel, cast(Any, source)),
    )
    return value, video, source


def test_video_with_playlist_context_routes_to_video_once() -> None:
    value, video, source = controller()
    routes: list[object] = []
    value.route_requested.connect(routes.append)

    assert value.submit_url("https://www.youtube.com/watch?v=abcdefghijk&list=PL123")

    assert routes == [SourceKind.VIDEO]
    assert video.urls == ["https://www.youtube.com/watch?v=abcdefghijk"]
    assert source.urls == []
    assert value.snapshot.playlist_context is not None
    assert value.snapshot.playlist_context.external_id == "PL123"


def test_playlist_and_channel_route_to_source_panel() -> None:
    value, _video, source = controller()
    assert value.submit_url("https://www.youtube.com/playlist?list=PL123")
    source.busy = False
    source.state_changed.emit(SourceAnalysisState.COMPLETED)
    assert value.submit_url("https://www.youtube.com/@canal")

    assert source.urls == [
        "https://www.youtube.com/playlist?list=PL123",
        "https://www.youtube.com/@canal",
    ]


def test_partial_recoverable_error_preserves_result_flag() -> None:
    value, _video, source = controller()
    value.submit_url("https://www.youtube.com/playlist?list=PL123")

    source.state_changed.emit(SourceAnalysisState.PARTIAL)
    source.state_changed.emit(SourceAnalysisState.RECOVERABLE_ERROR)

    assert value.snapshot.phase is FlowPhase.RECOVERABLE_ERROR
    assert value.snapshot.has_partial_result


def test_superseding_request_waits_for_shutdown_and_ignores_old_terminal_state() -> None:
    value, video, source = controller()
    video.defer_shutdown = True
    value.submit_url("https://www.youtube.com/watch?v=abcdefghijk")

    assert value.submit_url("https://www.youtube.com/playlist?list=PL123")

    assert video.urls == ["https://www.youtube.com/watch?v=abcdefghijk"]
    assert source.urls == []
    video.state_changed.emit(VideoAnalysisState.COMPLETED)
    assert value.snapshot.phase is FlowPhase.CANCELLING
    video.finish_shutdown()
    assert source.urls == ["https://www.youtube.com/playlist?list=PL123"]
    assert value.snapshot.request_id == 2
    video.state_changed.emit(VideoAnalysisState.COMPLETED)
    current_phase: FlowPhase = value.snapshot.phase
    assert current_phase is FlowPhase.ANALYZING


def test_invalid_url_becomes_final_error_without_starting_a_panel() -> None:
    value, video, source = controller()

    assert not value.submit_url("https://example.com/not-youtube")

    assert value.snapshot.phase is FlowPhase.FINAL_ERROR
    assert video.urls == [] and source.urls == []


def test_panel_entry_is_bound_back_to_the_canonical_controller() -> None:
    value, video, _source = controller()
    assert video.dispatch is not None

    assert video.dispatch("https://www.youtube.com/watch?v=abcdefghijk&list=PL123")

    assert value.snapshot.kind is SourceKind.VIDEO
    assert value.snapshot.url == "https://www.youtube.com/watch?v=abcdefghijk"


def test_invalid_latest_request_clears_valid_pending_request() -> None:
    value, video, source = controller()
    video.defer_shutdown = True
    assert value.submit_url("https://www.youtube.com/watch?v=abcdefghijk")
    assert value.submit_url("https://www.youtube.com/playlist?list=PL123")

    assert not value.submit_url("https://example.com/latest-invalid")
    video.finish_shutdown()

    assert source.urls == []
    assert value.snapshot.phase is FlowPhase.FINAL_ERROR
    assert value.snapshot.url == "https://example.com/latest-invalid"


def test_invalid_request_invalidates_active_video_completion() -> None:
    value, video, _source = controller()
    completed: list[object] = []
    value.video_completed.connect(completed.append)
    assert value.submit_url("https://www.youtube.com/watch?v=abcdefghijk")

    assert not value.submit_url("invalid")
    video.state_changed.emit(VideoAnalysisState.COMPLETED)
    video.analysis_completed.emit(object())

    assert completed == []
    assert value.snapshot.phase is FlowPhase.FINAL_ERROR

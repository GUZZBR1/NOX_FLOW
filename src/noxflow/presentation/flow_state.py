from __future__ import annotations

from dataclasses import dataclass, replace
from enum import StrEnum

from noxflow.domain.source import SourceKind, SourceRef


class FlowPhase(StrEnum):
    EMPTY = "empty"
    VALIDATING = "validating"
    ANALYZING = "analyzing"
    PARTIAL = "partial"
    RESULT = "result"
    SELECTING = "selecting"
    CONFIGURING = "configuring"
    REVIEWING = "reviewing"
    ENQUEUEING = "enqueueing"
    ENQUEUED = "enqueued"
    RECOVERABLE_ERROR = "recoverable_error"
    FINAL_ERROR = "final_error"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"


@dataclass(frozen=True, slots=True)
class AnalysisFlowSnapshot:
    phase: FlowPhase = FlowPhase.EMPTY
    request_id: int = 0
    url: str | None = None
    kind: SourceKind | None = None
    playlist_context: SourceRef | None = None
    has_partial_result: bool = False


class InvalidFlowTransition(ValueError):
    pass


_TRANSITIONS: dict[FlowPhase, frozenset[FlowPhase]] = {
    FlowPhase.EMPTY: frozenset({FlowPhase.VALIDATING}),
    FlowPhase.VALIDATING: frozenset(
        {FlowPhase.ANALYZING, FlowPhase.FINAL_ERROR, FlowPhase.CANCELLING}
    ),
    FlowPhase.ANALYZING: frozenset(
        {
            FlowPhase.PARTIAL,
            FlowPhase.RESULT,
            FlowPhase.RECOVERABLE_ERROR,
            FlowPhase.FINAL_ERROR,
            FlowPhase.CANCELLING,
        }
    ),
    FlowPhase.PARTIAL: frozenset(
        {
            FlowPhase.RESULT,
            FlowPhase.SELECTING,
            FlowPhase.CONFIGURING,
            FlowPhase.RECOVERABLE_ERROR,
            FlowPhase.FINAL_ERROR,
            FlowPhase.CANCELLING,
        }
    ),
    FlowPhase.RESULT: frozenset({FlowPhase.SELECTING, FlowPhase.CONFIGURING, FlowPhase.CANCELLING}),
    FlowPhase.SELECTING: frozenset({FlowPhase.CONFIGURING}),
    FlowPhase.CONFIGURING: frozenset({FlowPhase.REVIEWING}),
    FlowPhase.REVIEWING: frozenset({FlowPhase.CONFIGURING, FlowPhase.ENQUEUEING}),
    FlowPhase.ENQUEUEING: frozenset(
        {FlowPhase.ENQUEUED, FlowPhase.RECOVERABLE_ERROR, FlowPhase.FINAL_ERROR}
    ),
    FlowPhase.RECOVERABLE_ERROR: frozenset({FlowPhase.CANCELLING}),
    FlowPhase.FINAL_ERROR: frozenset({FlowPhase.CANCELLING}),
    FlowPhase.CANCELLED: frozenset({FlowPhase.CANCELLING}),
    FlowPhase.CANCELLING: frozenset({FlowPhase.CANCELLED}),
}


def begin(
    snapshot: AnalysisFlowSnapshot,
    *,
    url: str,
    kind: SourceKind,
    playlist_context: SourceRef | None = None,
) -> AnalysisFlowSnapshot:
    return AnalysisFlowSnapshot(
        phase=FlowPhase.VALIDATING,
        request_id=snapshot.request_id + 1,
        url=url,
        kind=kind,
        playlist_context=playlist_context,
    )


def transition(
    snapshot: AnalysisFlowSnapshot,
    target: FlowPhase,
    *,
    has_partial_result: bool | None = None,
) -> AnalysisFlowSnapshot:
    if target not in _TRANSITIONS.get(snapshot.phase, frozenset()):
        raise InvalidFlowTransition(f"{snapshot.phase.value} -> {target.value}")
    partial = snapshot.has_partial_result
    if target is FlowPhase.PARTIAL:
        partial = True
    if has_partial_result is not None:
        partial = has_partial_result
    return replace(snapshot, phase=target, has_partial_result=partial)

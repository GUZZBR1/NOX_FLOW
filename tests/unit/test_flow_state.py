from dataclasses import FrozenInstanceError

import pytest

from noxflow.domain.source import SourceKind
from noxflow.presentation.flow_state import (
    AnalysisFlowSnapshot,
    FlowPhase,
    InvalidFlowTransition,
    begin,
    transition,
)


def test_begin_increments_request_and_captures_canonical_request() -> None:
    first = begin(
        AnalysisFlowSnapshot(),
        url="https://www.youtube.com/watch?v=abcdefghijk",
        kind=SourceKind.VIDEO,
    )
    second = begin(
        first,
        url="https://www.youtube.com/playlist?list=PL123",
        kind=SourceKind.PLAYLIST,
    )

    assert first.request_id == 1
    assert second.request_id == 2
    assert second.phase is FlowPhase.VALIDATING


def test_valid_journey_and_partial_result_are_preserved() -> None:
    value = begin(
        AnalysisFlowSnapshot(),
        url="https://www.youtube.com/playlist?list=PL123",
        kind=SourceKind.PLAYLIST,
    )
    value = transition(value, FlowPhase.ANALYZING)
    value = transition(value, FlowPhase.PARTIAL)
    value = transition(value, FlowPhase.RECOVERABLE_ERROR)

    assert value.has_partial_result


def test_invalid_transition_does_not_mutate_snapshot() -> None:
    value = AnalysisFlowSnapshot()

    with pytest.raises(InvalidFlowTransition):
        transition(value, FlowPhase.RESULT)

    assert value == AnalysisFlowSnapshot()


def test_snapshot_is_immutable_and_contains_no_queue_state() -> None:
    value = AnalysisFlowSnapshot()

    with pytest.raises(FrozenInstanceError):
        value.phase = FlowPhase.RESULT  # type: ignore[misc]

    assert not hasattr(value, "job")
    assert not hasattr(value, "progress")

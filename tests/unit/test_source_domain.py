from __future__ import annotations

from datetime import date

import pytest

from noxflow.domain.errors import ValidationError
from noxflow.domain.source import (
    LocalItemState,
    SourceAnalysisError,
    SourceAnalysisErrorCode,
    SourceAnalysisState,
    SourceItem,
    SourceKind,
    SourceRef,
)
from noxflow.domain.video import Availability


def test_source_ref_validates_required_fields() -> None:
    ref = SourceRef(
        kind=SourceKind.PLAYLIST,
        external_id="PLabc",
        canonical_url="https://www.youtube.com/playlist?list=PLabc",
    )
    assert ref.kind is SourceKind.PLAYLIST
    assert ref.external_id == "PLabc"


def test_source_ref_rejects_empty_external_id() -> None:
    with pytest.raises(ValidationError):
        SourceRef(
            kind=SourceKind.PLAYLIST,
            external_id="",
            canonical_url="https://www.youtube.com/playlist?list=PLabc",
        )


def test_source_ref_rejects_empty_canonical_url() -> None:
    with pytest.raises(ValidationError):
        SourceRef(
            kind=SourceKind.PLAYLIST,
            external_id="PLabc",
            canonical_url="",
        )


def test_source_ref_rejects_non_http_scheme() -> None:
    with pytest.raises(ValidationError):
        SourceRef(
            kind=SourceKind.PLAYLIST,
            external_id="PLabc",
            canonical_url="ftp://example.com/playlist",
        )


def test_source_ref_repr_redacts_external_id() -> None:
    ref = SourceRef(
        kind=SourceKind.PLAYLIST,
        external_id="PLabc123",
        canonical_url="https://www.youtube.com/playlist?list=PLabc123",
    )
    assert "PLabc123" not in repr(ref)


def test_source_item_validates_required_fields() -> None:
    item = SourceItem(
        video_id="dQw4w9WgXcQ",
        title="T",
    )
    assert item.video_id == "dQw4w9WgXcQ"
    assert item.title == "T"
    assert item.position is None
    assert item.upload_date is None
    assert item.duration_seconds is None
    assert item.availability is Availability.UNKNOWN


def test_source_item_rejects_invalid_video_id() -> None:
    with pytest.raises(ValidationError):
        SourceItem(video_id="bad", title="T")


def test_source_item_rejects_empty_title() -> None:
    with pytest.raises(ValidationError):
        SourceItem(video_id="dQw4w9WgXcQ", title="")


def test_source_item_rejects_negative_position() -> None:
    with pytest.raises(ValidationError):
        SourceItem(video_id="dQw4w9WgXcQ", title="T", position=-1)


def test_source_item_rejects_negative_duration() -> None:
    with pytest.raises(ValidationError):
        SourceItem(video_id="dQw4w9WgXcQ", title="T", duration_seconds=-1)


def test_source_item_rejects_infinite_duration() -> None:
    with pytest.raises(ValidationError):
        SourceItem(video_id="dQw4w9WgXcQ", title="T", duration_seconds=float("inf"))


def test_source_item_rejects_oversized_title() -> None:
    with pytest.raises(ValidationError):
        SourceItem(video_id="dQw4w9WgXcQ", title="T" * 600)


def test_source_item_duration_formatted() -> None:
    assert SourceItem("dQw4w9WgXcQ", "T", duration_seconds=59).duration_formatted == "0:59"
    assert SourceItem("dQw4w9WgXcQ", "T", duration_seconds=125).duration_formatted == "2:05"
    assert SourceItem("dQw4w9WgXcQ", "T", duration_seconds=3661).duration_formatted == "1:01:01"
    assert SourceItem("dQw4w9WgXcQ", "T", duration_seconds=None).duration_formatted is None
    assert SourceItem("dQw4w9WgXcQ", "T", duration_seconds=0).duration_formatted == "0:00"


def test_source_item_default_local_state() -> None:
    item = SourceItem(video_id="dQw4w9WgXcQ", title="T")
    assert item.local_state is LocalItemState.ANALYZED


def test_source_item_uses_supplied_date() -> None:
    item = SourceItem("dQw4w9WgXcQ", "T", upload_date=date(2024, 1, 1))
    assert item.upload_date == date(2024, 1, 1)


def test_source_analysis_state_enum_has_required_values() -> None:
    names = {s.name for s in SourceAnalysisState}
    assert "IDLE" in names
    assert "ANALYZING" in names
    assert "PARTIAL" in names
    assert "COMPLETED" in names
    assert "CANCELLING" in names
    assert "CANCELLED_PARTIAL" in names
    assert "FATAL_ERROR" in names
    assert "RECOVERABLE_ERROR" in names


def test_source_analysis_error_carries_code_and_message() -> None:
    error = SourceAnalysisError(
        code=SourceAnalysisErrorCode.NETWORK,
        user_message="Sem rede",
        technical_detail="dns failure",
    )
    assert error.code is SourceAnalysisErrorCode.NETWORK
    assert error.user_message == "Sem rede"
    assert error.technical_detail == "dns failure"

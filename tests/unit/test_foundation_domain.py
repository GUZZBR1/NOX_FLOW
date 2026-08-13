from enum import StrEnum

import pytest

from noxflow.domain.enums import (
    AnalysisStatus,
    ArtifactType,
    DiagnosticStatus,
    JobStatus,
    MediaStrategy,
    SourceType,
    SubtitleType,
)
from noxflow.domain.errors import (
    ConfigurationError,
    DiagnosticError,
    ExternalToolError,
    NoxFlowError,
    PersistenceError,
    ValidationError,
)
from noxflow.domain.values import ExternalIdentity


def test_external_identity_preserves_text_id() -> None:
    identity = ExternalIdentity(SourceType.VIDEO, "00123ABC")
    assert identity.external_id == "00123ABC"


@pytest.mark.parametrize("value", ["", "   ", "x" * 256])
def test_external_identity_rejects_invalid_values(value: str) -> None:
    with pytest.raises(ValidationError):
        ExternalIdentity(SourceType.VIDEO, value)


def test_foundation_errors_have_a_common_typed_base() -> None:
    for error_type in (ConfigurationError, PersistenceError, DiagnosticError, ExternalToolError):
        assert issubclass(error_type, NoxFlowError)


@pytest.mark.parametrize(
    "enum_type",
    [
        SourceType,
        AnalysisStatus,
        JobStatus,
        ArtifactType,
        SubtitleType,
        MediaStrategy,
        DiagnosticStatus,
    ],
)
def test_persisted_enums_reject_unknown_states(enum_type: type[StrEnum]) -> None:
    with pytest.raises(ValueError):
        enum_type("unknown")

from __future__ import annotations

from dataclasses import dataclass

from noxflow.domain.enums import SourceType
from noxflow.domain.errors import ValidationError


@dataclass(frozen=True, slots=True)
class ExternalIdentity:
    source_type: SourceType
    external_id: str

    def __post_init__(self) -> None:
        if not self.external_id or not self.external_id.strip():
            raise ValidationError("O identificador externo não pode estar vazio.")
        if len(self.external_id) > 255:
            raise ValidationError("O identificador externo excede 255 caracteres.")

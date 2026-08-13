"""Deterministic concurrency and retry policies for the persistent M6 queue."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum

from noxflow.domain.errors import ValidationError
from noxflow.domain.queue import QueueErrorCode, ResourceClass


class FailureClass(StrEnum):
    TRANSIENT = "transient"
    PERMANENT = "permanent"
    CANCELLED = "cancelled"
    INTERRUPTED = "interrupted"


@dataclass(frozen=True, slots=True)
class RetryDecision:
    failure_class: FailureClass
    should_retry: bool
    due_at: datetime | None = None
    terminal_error: QueueErrorCode | None = None

    def __post_init__(self) -> None:
        if self.should_retry != (self.due_at is not None):
            raise ValidationError("decisão de retry incoerente")
        if self.due_at is not None and self.due_at.tzinfo is None:
            raise ValidationError("prazo de retry deve possuir fuso horário")


@dataclass(frozen=True, slots=True)
class ConcurrencyPolicy:
    """Bounded scheduler slots; configuration changes apply to future claims."""

    limit: int = 2
    heavy_ffmpeg_limit: int = 1

    def __post_init__(self) -> None:
        if isinstance(self.limit, bool) or not 1 <= self.limit <= 4:
            raise ValidationError("concorrência deve estar entre 1 e 4")
        if (
            isinstance(self.heavy_ffmpeg_limit, bool)
            or not 1 <= self.heavy_ffmpeg_limit <= self.limit
        ):
            raise ValidationError(
                "limite de FFmpeg pesado deve estar entre 1 e a concorrência geral"
            )

    def can_claim(
        self,
        resource_class: ResourceClass,
        *,
        running_total: int,
        running_heavy_ffmpeg: int,
    ) -> bool:
        if running_total < 0 or running_heavy_ffmpeg < 0:
            raise ValidationError("contadores de concorrência inválidos")
        if running_heavy_ffmpeg > running_total:
            raise ValidationError("contagem de FFmpeg pesado excede tarefas em execução")
        if running_total >= self.limit:
            return False
        return not (
            resource_class is ResourceClass.FFMPEG_HEAVY
            and running_heavy_ffmpeg >= self.heavy_ffmpeg_limit
        )


_TRANSIENT_CODES = frozenset(
    {
        "network_error",
        "network_temporary",
        "http_temporary",
        "http_408",
        "http_425",
        "http_429",
        "http_500",
        "http_502",
        "http_503",
        "http_504",
        "timeout",
        "process_exit_recoverable",
        "download_failed_transient",
    }
)
_CANCELLED_CODES = frozenset({"cancelled", QueueErrorCode.QUEUE_CANCELLED.value})
_INTERRUPTED_CODES = frozenset({"interrupted", QueueErrorCode.INTERRUPTED.value})


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    """Conservative automatic retry: one initial attempt plus two retries."""

    max_attempts: int = 3
    backoff_seconds: tuple[int, ...] = (2, 5)

    def __post_init__(self) -> None:
        if isinstance(self.max_attempts, bool) or self.max_attempts < 1:
            raise ValidationError("limite de tentativas inválido")
        if len(self.backoff_seconds) < self.max_attempts - 1:
            raise ValidationError("backoff insuficiente para o limite de tentativas")
        if any(
            isinstance(delay, bool) or delay < 1 or delay > 300 for delay in self.backoff_seconds
        ):
            raise ValidationError("backoff deve ficar entre 1 e 300 segundos")
        if any(
            later < earlier
            for earlier, later in zip(self.backoff_seconds, self.backoff_seconds[1:], strict=False)
        ):
            raise ValidationError("backoff deve ser não decrescente")

    def classify(self, error_code: str | StrEnum) -> FailureClass:
        normalized = str(error_code).strip().lower()
        if isinstance(error_code, StrEnum):
            normalized = error_code.value.strip().lower()
        if normalized in _CANCELLED_CODES:
            return FailureClass.CANCELLED
        if normalized in _INTERRUPTED_CODES:
            return FailureClass.INTERRUPTED
        if normalized in _TRANSIENT_CODES or normalized.startswith("http_5"):
            return FailureClass.TRANSIENT
        return FailureClass.PERMANENT

    def decide(
        self,
        *,
        attempt_number: int,
        error_code: str | StrEnum,
        now: datetime,
    ) -> RetryDecision:
        if isinstance(attempt_number, bool) or attempt_number < 1:
            raise ValidationError("número da tentativa inválido")
        if now.tzinfo is None:
            raise ValidationError("relógio de retry deve possuir fuso horário")
        failure_class = self.classify(error_code)
        if failure_class is not FailureClass.TRANSIENT:
            terminal = (
                QueueErrorCode.QUEUE_CANCELLED
                if failure_class is FailureClass.CANCELLED
                else QueueErrorCode.INTERRUPTED
                if failure_class is FailureClass.INTERRUPTED
                else None
            )
            return RetryDecision(failure_class, False, terminal_error=terminal)
        if attempt_number >= self.max_attempts:
            return RetryDecision(
                failure_class,
                False,
                terminal_error=QueueErrorCode.RETRY_EXHAUSTED,
            )
        delay = self.backoff_seconds[attempt_number - 1]
        return RetryDecision(failure_class, True, due_at=now + timedelta(seconds=delay))

"""Presentation-neutral contracts for persisted operation history."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Protocol


@dataclass(frozen=True, slots=True)
class HistoryFilter:
    search: str = ""
    operation_id: str | None = None
    artifact_type: str | None = None
    state: str | None = None
    started_from: datetime | None = None
    started_until: datetime | None = None

    def __post_init__(self) -> None:
        if self.started_from is not None and (
            self.started_from.tzinfo is None or self.started_from.utcoffset() is None
        ):
            raise ValueError("history start date must be timezone-aware")
        if self.started_until is not None and (
            self.started_until.tzinfo is None or self.started_until.utcoffset() is None
        ):
            raise ValueError("history end date must be timezone-aware")
        if (
            self.started_from is not None
            and self.started_until is not None
            and self.started_from > self.started_until
        ):
            raise ValueError("history date range is inverted")


@dataclass(frozen=True, slots=True)
class HistoryRecord:
    operation_id: str
    title: str
    source: str
    artifact_type: str
    state: str
    occurred_at: datetime
    relative_path: str | None = None
    result: str = ""


@dataclass(frozen=True, slots=True)
class HistoryPage:
    offset: int
    total: int
    records: tuple[HistoryRecord, ...]

    def __post_init__(self) -> None:
        if self.offset < 0 or self.total < 0 or self.offset + len(self.records) > self.total:
            raise ValueError("invalid history page")


class HistoryRepository(Protocol):
    def list_history(
        self,
        filters: HistoryFilter,
        *,
        offset: int = 0,
        limit: int = 100,
    ) -> HistoryPage: ...


@dataclass(frozen=True, slots=True)
class HistoryRowSnapshot:
    operation_id: str
    title: str
    source: str
    artifact_type: str
    result: str
    occurred_at: datetime
    destination: str
    state: str
    destination_available: bool = False


@dataclass(frozen=True, slots=True)
class HistoryPageSnapshot:
    generation: int
    offset: int
    total: int
    rows: tuple[HistoryRowSnapshot, ...]

    def __post_init__(self) -> None:
        if self.generation < 0 or self.offset < 0 or self.total < 0:
            raise ValueError("invalid history snapshot")
        if self.offset + len(self.rows) > self.total:
            raise ValueError("history snapshot exceeds total")


PageCompleted = Callable[[HistoryPageSnapshot], None]
ActionCompleted = Callable[[int, str], None]
OperationFailed = Callable[[int, str], None]
PathAction = Callable[[Path], None]


class HistoryUiFacade(Protocol):
    def request_page(
        self,
        filters: HistoryFilter,
        *,
        offset: int,
        limit: int,
        generation: int,
        completed: PageCompleted,
        failed: OperationFailed,
    ) -> None: ...

    def open_file(
        self,
        operation_id: str,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None: ...

    def open_folder(
        self,
        operation_id: str,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None: ...

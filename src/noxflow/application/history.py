"""Application facade for paginated history and safe result actions."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path, PurePath
from threading import Lock
from typing import TypeVar

from noxflow.ports.history import (
    ActionCompleted,
    HistoryFilter,
    HistoryPageSnapshot,
    HistoryRepository,
    HistoryRowSnapshot,
    OperationFailed,
    PageCompleted,
    PathAction,
)

_T = TypeVar("_T")


class HistoryService:
    """Keep database and filesystem work outside the presentation thread."""

    def __init__(
        self,
        repository: HistoryRepository,
        results_root: Path,
        *,
        open_file: PathAction,
        open_folder: PathAction,
    ) -> None:
        self._repository = repository
        self._results_root = results_root.resolve()
        self._open_file = open_file
        self._open_folder = open_folder
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="noxflow-history")
        self._lock = Lock()
        self._closed = False

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
        self._executor.shutdown(wait=False, cancel_futures=True)

    def request_page(
        self,
        filters: HistoryFilter,
        *,
        offset: int,
        limit: int,
        generation: int,
        completed: PageCompleted,
        failed: OperationFailed,
    ) -> None:
        self._submit(
            generation,
            lambda: self._page(filters, offset=offset, limit=limit, generation=generation),
            completed,
            failed,
        )

    def open_file(
        self,
        operation_id: str,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None:
        self._action(
            operation_id,
            generation=generation,
            folder=False,
            completed=completed,
            failed=failed,
        )

    def open_folder(
        self,
        operation_id: str,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None:
        self._action(
            operation_id,
            generation=generation,
            folder=True,
            completed=completed,
            failed=failed,
        )

    def _page(
        self, filters: HistoryFilter, *, offset: int, limit: int, generation: int
    ) -> HistoryPageSnapshot:
        page = self._repository.list_history(filters, offset=offset, limit=limit)
        rows = tuple(
            HistoryRowSnapshot(
                operation_id=record.operation_id,
                title=record.title,
                source=record.source,
                artifact_type=record.artifact_type,
                result=record.result,
                occurred_at=record.occurred_at,
                destination=record.relative_path or "",
                state=record.state,
                destination_available=self._safe_result(record.relative_path) is not None,
            )
            for record in page.records
        )
        return HistoryPageSnapshot(generation, page.offset, page.total, rows)

    def _action(
        self,
        operation_id: str,
        *,
        generation: int,
        folder: bool,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None:
        def perform() -> str:
            page = self._repository.list_history(
                HistoryFilter(operation_id=operation_id), offset=0, limit=1
            )
            record = next(
                (item for item in page.records if item.operation_id == operation_id), None
            )
            path = self._safe_result(None if record is None else record.relative_path)
            if path is None:
                raise ValueError("O arquivo não existe mais ou o destino é inválido.")
            if folder:
                self._open_folder(path.parent)
                return "Solicitação para abrir a pasta enviada ao sistema."
            self._open_file(path)
            return "Solicitação para abrir o arquivo enviada ao sistema."

        self._submit(
            generation,
            perform,
            lambda message: completed(generation, message),
            failed,
        )

    def _safe_result(self, relative_path: str | None) -> Path | None:
        if relative_path is None or not relative_path.strip():
            return None
        relative = PurePath(relative_path)
        if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
            return None
        # PurePath on POSIX does not consider Windows drive/UNC strings absolute.
        if "\\" in relative_path or ":" in relative.parts[0]:
            return None
        candidate = (self._results_root / relative_path).resolve()
        if not candidate.is_relative_to(self._results_root) or not candidate.is_file():
            return None
        return candidate

    def _submit(
        self,
        generation: int,
        operation: Callable[[], _T],
        completed: Callable[[_T], None],
        failed: OperationFailed,
    ) -> None:
        with self._lock:
            if self._closed:
                failed(generation, "O histórico já foi encerrado.")
                return
            future = self._executor.submit(operation)

        def done(result: Future[_T]) -> None:
            try:
                completed(result.result())
            except Exception as error:
                failed(generation, str(error) or "Não foi possível consultar o histórico.")

        future.add_done_callback(done)

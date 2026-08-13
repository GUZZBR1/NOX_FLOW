from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from threading import Event

from noxflow.application.history import HistoryService
from noxflow.ports.history import HistoryFilter, HistoryPage, HistoryPageSnapshot, HistoryRecord

NOW = datetime(2026, 8, 13, 12, tzinfo=UTC)


class HistoryRepositoryStub:
    def __init__(self, record: HistoryRecord) -> None:
        self.record = record
        self.calls: list[tuple[HistoryFilter, int, int]] = []

    def list_history(
        self, filters: HistoryFilter, *, offset: int = 0, limit: int = 100
    ) -> HistoryPage:
        self.calls.append((filters, offset, limit))
        records = (self.record,) if filters.operation_id in {None, self.record.operation_id} else ()
        return HistoryPage(offset, len(records), records)


def test_history_service_exposes_existing_result_only_through_callbacks(tmp_path: Path) -> None:
    results = tmp_path / "results"
    target = results / "Canal" / "video.mp4"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"media")
    repository = HistoryRepositoryStub(
        HistoryRecord(
            "task-1", "Título", "youtube-id", "video", "completed", NOW, "Canal/video.mp4"
        )
    )
    opened: list[Path] = []
    service = HistoryService(
        repository, results, open_file=opened.append, open_folder=opened.append
    )
    done = Event()
    pages: list[HistoryPageSnapshot] = []

    def page_completed(page: HistoryPageSnapshot) -> None:
        pages.append(page)
        done.set()

    try:
        service.request_page(
            HistoryFilter(),
            offset=0,
            limit=25,
            generation=4,
            completed=page_completed,
            failed=lambda _generation, _message: done.set(),
        )
        assert done.wait(2)
        assert pages[0].rows[0].destination_available
        assert repository.calls[0][1:] == (0, 25)

        done.clear()
        service.open_file(
            "task-1",
            generation=4,
            completed=lambda _generation, _message: done.set(),
            failed=lambda _generation, _message: done.set(),
        )
        assert done.wait(2)
        assert opened == [target.resolve()]
    finally:
        service.close()


def test_history_service_rejects_escape_and_missing_file_without_calling_opener(
    tmp_path: Path,
) -> None:
    results = tmp_path / "results"
    results.mkdir()
    opened: list[Path] = []
    for relative_path in ("../outside.mp4", "/tmp/outside.mp4", r"C:\outside.mp4", "gone.mp4"):
        repository = HistoryRepositoryStub(
            HistoryRecord("task-1", "Título", "id", "video", "completed", NOW, relative_path)
        )
        service = HistoryService(
            repository, results, open_file=opened.append, open_folder=opened.append
        )
        done = Event()
        failures: list[str] = []

        def completed(_generation: int, _message: str, event: Event = done) -> None:
            event.set()

        def failed(
            _generation: int,
            message: str,
            values: list[str] = failures,
            event: Event = done,
        ) -> None:
            values.append(message)
            event.set()

        try:
            service.open_file(
                "task-1",
                generation=1,
                completed=completed,
                failed=failed,
            )
            assert done.wait(2)
            assert failures == ["O arquivo não existe mais ou o destino é inválido."]
        finally:
            service.close()
    assert opened == []

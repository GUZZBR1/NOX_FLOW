from __future__ import annotations

from typing import Any

import pytest
from PySide6.QtCore import Qt
from pytestqt.qtbot import QtBot

from noxflow.application.queue_view import (
    ActionCompleted,
    OperationFailed,
    PageCompleted,
    QueueCountersSnapshot,
    QueuePageSnapshot,
    QueueRowSnapshot,
    RecoveryCompleted,
    RecoverySnapshot,
)
from noxflow.domain.queue import ArtifactKind, ArtifactTaskState, RecoveryAction, TaskProgress
from noxflow.presentation.queue_model import QueueColumn, QueueTableModel
from noxflow.presentation.queue_panel import QueuePanel


def download_row(
    index: int,
    *,
    state: ArtifactTaskState = ArtifactTaskState.PENDING,
    title: str | None = None,
) -> QueueRowSnapshot:
    return QueueRowSnapshot(
        job_id=f"job-{index}",
        task_id=f"task-{index}",
        item=title or f"Vídeo {index}",
        artifact=ArtifactKind.VIDEO,
        state=state,
        attempt=1 if state is not ArtifactTaskState.PENDING else 0,
        progress=TaskProgress(1, 512, 1024, 256, 2) if state is ArtifactTaskState.RUNNING else None,
        short_error="rede indisponível" if state is ArtifactTaskState.FAILED else None,
    )


class DownloadsFacade:
    def __init__(self, rows: tuple[QueueRowSnapshot, ...]) -> None:
        self.rows = rows
        self.requests: list[tuple[int, int]] = []
        self.actions: list[tuple[str, str | None]] = []

    def request_page(
        self,
        *,
        offset: int,
        limit: int,
        generation: int,
        completed: PageCompleted,
        failed: OperationFailed,
    ) -> None:
        del failed
        self.requests.append((offset, limit))
        page = self.rows[offset : offset + limit]
        states = tuple(item.state for item in self.rows)
        completed(
            QueuePageSnapshot(
                generation=generation,
                offset=offset,
                total_rows=len(self.rows),
                rows=page,
                counters=QueueCountersSnapshot(
                    pending=sum(
                        state
                        in {
                            ArtifactTaskState.PENDING,
                            ArtifactTaskState.READY,
                            ArtifactTaskState.RETRY_WAIT,
                            ArtifactTaskState.PAUSED,
                        }
                        for state in states
                    ),
                    running=states.count(ArtifactTaskState.RUNNING),
                    completed=states.count(ArtifactTaskState.COMPLETED),
                    failed=states.count(ArtifactTaskState.FAILED),
                    cancelled=states.count(ArtifactTaskState.CANCELLED),
                ),
                paused=False,
            )
        )

    def request_recovery(
        self,
        *,
        generation: int,
        completed: RecoveryCompleted,
        failed: OperationFailed,
    ) -> None:
        del failed
        completed(RecoverySnapshot(generation, ()))

    def _complete(
        self,
        name: str,
        target: str | None,
        generation: int,
        completed: ActionCompleted,
    ) -> None:
        self.actions.append((name, target))
        completed(generation, "Ação concluída.")

    def pause_queue(self, **kwargs: Any) -> None:
        self._complete("pause", None, kwargs["generation"], kwargs["completed"])

    def resume_queue(self, **kwargs: Any) -> None:
        self._complete("resume", None, kwargs["generation"], kwargs["completed"])

    def cancel_job(self, job_id: str, **kwargs: Any) -> None:
        self._complete("cancel_job", job_id, kwargs["generation"], kwargs["completed"])

    def cancel_task(self, task_id: str, **kwargs: Any) -> None:
        self._complete("cancel_task", task_id, kwargs["generation"], kwargs["completed"])

    def cancel_all(self, **kwargs: Any) -> None:
        self._complete("cancel_all", None, kwargs["generation"], kwargs["completed"])

    def manual_retry(self, task_id: str, **kwargs: Any) -> None:
        self._complete("retry", task_id, kwargs["generation"], kwargs["completed"])

    def resolve_recovery(
        self,
        task_id: str,
        action: RecoveryAction,
        **kwargs: Any,
    ) -> None:
        del action
        self._complete("recovery", task_id, kwargs["generation"], kwargs["completed"])


def test_download_columns_make_current_work_and_transfer_metrics_explicit(qtbot: QtBot) -> None:
    facade = DownloadsFacade((download_row(1, state=ArtifactTaskState.RUNNING),))
    model = QueueTableModel(facade.request_page)
    model.refresh()
    qtbot.waitUntil(lambda: model.rowCount() == 1)

    assert model.headerData(QueueColumn.ACTION, Qt.Orientation.Horizontal) == "Ação atual"
    assert model.data(model.index(0, QueueColumn.ACTION)) == "Processando vídeo"
    assert model.data(model.index(0, QueueColumn.SIZE)) == "512 B / 1.0 KiB"
    assert "256 B/s" in str(model.data(model.index(0, QueueColumn.SPEED)))
    assert "0:02 restantes" in str(model.data(model.index(0, QueueColumn.SPEED)))


@pytest.mark.parametrize("count", (1, 100, 1_000, 10_000))
def test_download_volume_matrix_remains_paginated(qtbot: QtBot, count: int) -> None:
    facade = DownloadsFacade(tuple(download_row(index) for index in range(count)))
    model = QueueTableModel(facade.request_page)
    model.refresh()
    qtbot.waitUntil(lambda: model.rowCount() == min(count, 200))
    assert model.total_rows == count
    assert facade.requests == [(0, 200)]


def test_active_filter_reads_all_ten_thousand_real_rows_in_bounded_pages(qtbot: QtBot) -> None:
    rows = tuple(
        download_row(
            index,
            state=ArtifactTaskState.RUNNING if index == 9_999 else ArtifactTaskState.COMPLETED,
            title="Agulha no fim" if index == 9_999 else None,
        )
        for index in range(10_000)
    )
    facade = DownloadsFacade(rows)
    panel = QueuePanel(facade, refresh_interval_ms=60_000)
    qtbot.addWidget(panel)

    # The permanent active-only filter starts scanning immediately (there is
    # no user-driven search to wait on anymore), so the model can race
    # straight past any intermediate row count to the fully-scanned end
    # state within a single event-loop pass; only that end state is stable
    # enough to assert on.
    qtbot.waitUntil(
        lambda: panel.model.rowCount() == 10_000 and panel.filter_model.rowCount() == 1,
        timeout=5_000,
    )

    assert panel.filter_model.data(panel.filter_model.index(0, QueueColumn.ITEM)) == "Agulha no fim"
    assert facade.requests[0] == (0, 200)
    assert all(limit == 200 for _offset, limit in facade.requests)
    assert set(facade.requests) == {(offset, 200) for offset in range(0, 10_000, 200)}
    panel.stop_refresh()


def test_empty_and_no_active_states_are_distinct(qtbot: QtBot) -> None:
    empty_panel = QueuePanel(DownloadsFacade(()), refresh_interval_ms=60_000)
    qtbot.addWidget(empty_panel)
    qtbot.waitUntil(lambda: empty_panel.model.total_rows == 0)
    assert empty_panel.results_stack.currentWidget() is empty_panel.empty_state
    assert empty_panel.empty_title.text() == "Nenhum download ainda"
    empty_panel.stop_refresh()

    panel = QueuePanel(
        DownloadsFacade((download_row(1, state=ArtifactTaskState.COMPLETED),)),
        refresh_interval_ms=60_000,
    )
    qtbot.addWidget(panel)
    qtbot.waitUntil(lambda: panel.model.rowCount() == 1)
    qtbot.waitUntil(lambda: panel.empty_title.text() == "Nenhum download em andamento")
    assert "Histórico" in panel.empty_detail.text()
    panel.stop_refresh()

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtWidgets import QMessageBox, QWidget
from pytestqt.qtbot import QtBot

from noxflow.application.queue_view import (
    ActionCompleted,
    OperationFailed,
    PageCompleted,
    QueueCountersSnapshot,
    QueuePageSnapshot,
    QueueRowSnapshot,
    RecoveryCompleted,
    RecoveryRowSnapshot,
    RecoverySnapshot,
)
from noxflow.domain.queue import ArtifactKind, ArtifactTaskState, RecoveryAction, TaskProgress
from noxflow.presentation.queue_model import QueueColumn, QueueTableModel
from noxflow.presentation.queue_panel import QueuePanel


def click(qtbot: QtBot, widget: QWidget) -> None:
    qtbot.mouseClick(widget, Qt.MouseButton.LeftButton)  # type: ignore[no-untyped-call]


def row(index: int, *, state: ArtifactTaskState = ArtifactTaskState.PENDING) -> QueueRowSnapshot:
    return QueueRowSnapshot(
        f"job-{index}",
        f"task-{index}",
        f"Vídeo {index}",
        ArtifactKind.VIDEO,
        state,
        attempt=1 if state is not ArtifactTaskState.PENDING else 0,
        progress=TaskProgress(1, 512, 1024, 256.0, 2.0)
        if state is ArtifactTaskState.RUNNING
        else None,
        short_error="tempo esgotado" if state is ArtifactTaskState.FAILED else None,
        completed_artifacts=1 if state is ArtifactTaskState.COMPLETED else 0,
        total_artifacts=3,
    )


class FakeFacade:
    def __init__(self, total: int = 3) -> None:
        self.total = total
        self.paused = False
        self.actions: list[tuple[str, str | None, RecoveryAction | None]] = []
        self.recovery_rows: tuple[RecoveryRowSnapshot, ...] = ()
        self.page_limits: list[tuple[int, int]] = []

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
        self.page_limits.append((offset, limit))
        values = tuple(row(index) for index in range(offset, min(offset + limit, self.total)))
        completed(
            QueuePageSnapshot(
                generation,
                offset,
                self.total,
                values,
                QueueCountersSnapshot(pending=self.total),
                self.paused,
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
        completed(RecoverySnapshot(generation, self.recovery_rows))

    def _complete(
        self,
        action: str,
        target: str | None,
        *,
        generation: int,
        completed: ActionCompleted,
    ) -> None:
        self.actions.append((action, target, None))
        completed(generation, f"{action} concluído")

    def pause_queue(
        self, *, generation: int, completed: ActionCompleted, failed: OperationFailed
    ) -> None:
        del failed
        self.paused = True
        self._complete("pause", None, generation=generation, completed=completed)

    def resume_queue(
        self, *, generation: int, completed: ActionCompleted, failed: OperationFailed
    ) -> None:
        del failed
        self.paused = False
        self._complete("resume", None, generation=generation, completed=completed)

    def cancel_job(
        self,
        job_id: str,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None:
        del failed
        self._complete("cancel_job", job_id, generation=generation, completed=completed)

    def cancel_task(
        self,
        task_id: str,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None:
        del failed
        self._complete("cancel_task", task_id, generation=generation, completed=completed)

    def cancel_all(
        self, *, generation: int, completed: ActionCompleted, failed: OperationFailed
    ) -> None:
        del failed
        self._complete("cancel_all", None, generation=generation, completed=completed)

    def manual_retry(
        self,
        task_id: str,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None:
        del failed
        self._complete("retry", task_id, generation=generation, completed=completed)

    def resolve_recovery(
        self,
        task_id: str,
        action: RecoveryAction,
        *,
        generation: int,
        completed: ActionCompleted,
        failed: OperationFailed,
    ) -> None:
        del failed
        self.actions.append(("recovery", task_id, action))
        completed(generation, "recovery concluído")


def test_queue_model_formats_real_progress_attempt_error_and_artifacts(qtbot: QtBot) -> None:
    values = (
        row(0, state=ArtifactTaskState.RUNNING),
        QueueRowSnapshot(
            "job-1",
            "task-1",
            "Áudio",
            ArtifactKind.AUDIO,
            ArtifactTaskState.FAILED,
            attempt=3,
            short_error="sem espaço",
        ),
        QueueRowSnapshot(
            "job-2",
            "task-2",
            "Legenda",
            ArtifactKind.TRANSCRIPT,
            ArtifactTaskState.SKIPPED_DUPLICATE,
        ),
    )

    def request(**kwargs: Any) -> None:
        completed = kwargs["completed"]
        completed(
            QueuePageSnapshot(
                kwargs["generation"],
                kwargs["offset"],
                3,
                values,
                QueueCountersSnapshot(running=1, failed=1, completed=1),
                False,
            )
        )

    model = QueueTableModel(request)
    model.refresh()
    qtbot.waitUntil(lambda: model.rowCount() == 3)

    assert model.data(model.index(0, QueueColumn.ITEM)) == "Vídeo 0 (0/3 artefatos)"
    progress = str(model.data(model.index(0, QueueColumn.PROGRESS)))
    assert "50.0%" in progress and "512 B/1.0 KiB" in progress and "ETA 0:02" in progress
    assert model.data(model.index(1, QueueColumn.ARTIFACT)) == "MP3"
    assert model.data(model.index(1, QueueColumn.ATTEMPT)) == "3/3"
    assert model.data(model.index(1, QueueColumn.ERROR)) == "sem espaço"
    assert model.data(model.index(2, QueueColumn.STATE)) == "Duplicado íntegro"


def test_ten_thousand_rows_are_loaded_in_bounded_pages_not_widgets(qtbot: QtBot) -> None:
    facade = FakeFacade(total=10_000)
    model = QueueTableModel(facade.request_page, page_size=200)

    model.refresh()
    qtbot.waitUntil(lambda: model.rowCount() == 200)
    assert facade.page_limits == [(0, 200)]
    assert model.canFetchMore(QModelIndex())

    model.fetchMore(QModelIndex())
    qtbot.waitUntil(lambda: model.rowCount() == 400)
    assert facade.page_limits == [(0, 200), (200, 200)]
    assert model.rowCount() != 10_000


def test_old_generation_page_callback_is_ignored(qtbot: QtBot) -> None:
    callbacks: list[tuple[int, PageCompleted]] = []

    def delayed(**kwargs: Any) -> None:
        callbacks.append((kwargs["generation"], kwargs["completed"]))

    model = QueueTableModel(delayed)
    model.refresh()
    first_generation, first = callbacks[-1]
    model.refresh()
    second_generation, second = callbacks[-1]
    assert second_generation > first_generation
    first(
        QueuePageSnapshot(
            first_generation, 0, 1, (row(1),), QueueCountersSnapshot(pending=1), False
        )
    )
    qtbot.wait(10)
    assert model.rowCount() == 0
    second(
        QueuePageSnapshot(
            second_generation, 0, 1, (row(2),), QueueCountersSnapshot(pending=1), False
        )
    )
    qtbot.waitUntil(lambda: model.rowCount() == 1)
    assert model.row_snapshot(0).task_id == "task-2"  # type: ignore[union-attr]


def test_panel_exposes_queue_actions_counters_and_selection(qtbot: QtBot) -> None:
    facade = FakeFacade(total=2)
    panel = QueuePanel(facade, refresh_interval_ms=60_000)
    qtbot.addWidget(panel)
    panel.show()
    qtbot.waitUntil(lambda: panel.model.rowCount() == 2)
    panel.select_task_row(0)

    assert panel.pending_label.text() == "Pendentes: 2"
    assert panel.cancel_job_button.isEnabled()
    click(qtbot, panel.cancel_job_button)
    qtbot.waitUntil(lambda: bool(facade.actions))
    assert facade.actions[0] == ("cancel_job", "job-0", None)

    click(qtbot, panel.pause_button)
    qtbot.waitUntil(lambda: facade.paused)
    assert panel.resume_button.isEnabled()
    click(qtbot, panel.resume_button)
    qtbot.waitUntil(lambda: not facade.paused)
    panel.stop_refresh()


def test_interrupted_row_enables_cancel_buttons(qtbot: QtBot) -> None:
    class InterruptedFacade(FakeFacade):
        def request_page(
            self,
            *,
            offset: int,
            limit: int,
            generation: int,
            completed: PageCompleted,
            failed: OperationFailed,
        ) -> None:
            del failed, offset, limit
            completed(
                QueuePageSnapshot(
                    generation,
                    0,
                    1,
                    (row(0, state=ArtifactTaskState.INTERRUPTED),),
                    QueueCountersSnapshot(pending=1),
                    self.paused,
                )
            )

    facade = InterruptedFacade(total=1)
    panel = QueuePanel(facade, refresh_interval_ms=60_000)
    qtbot.addWidget(panel)
    qtbot.waitUntil(lambda: panel.model.rowCount() == 1)
    panel.select_task_row(0)

    assert panel.cancel_job_button.isEnabled()
    assert panel.cancel_task_button.isEnabled()
    panel.stop_refresh()


def test_cancel_all_requires_explicit_confirmation(qtbot: QtBot, monkeypatch: Any) -> None:
    facade = FakeFacade()
    panel = QueuePanel(facade, refresh_interval_ms=60_000)
    qtbot.addWidget(panel)
    qtbot.waitUntil(lambda: panel.model.rowCount() == 3)
    answers = iter((QMessageBox.StandardButton.Cancel, QMessageBox.StandardButton.Yes))
    monkeypatch.setattr(QMessageBox, "question", lambda *args, **kwargs: next(answers))

    click(qtbot, panel.cancel_all_button)
    assert not any(action[0] == "cancel_all" for action in facade.actions)
    click(qtbot, panel.cancel_all_button)
    qtbot.waitUntil(lambda: any(action[0] == "cancel_all" for action in facade.actions))
    panel.stop_refresh()


def test_recovery_ui_only_enables_resume_when_really_supported(qtbot: QtBot) -> None:
    facade = FakeFacade(total=0)
    facade.recovery_rows = (
        RecoveryRowSnapshot(
            "job-1",
            "task-1",
            "Vídeo interrompido",
            ArtifactKind.VIDEO,
            ArtifactTaskState.INTERRUPTED,
            1,
            "partial validável",
            resumable=False,
        ),
    )
    panel = QueuePanel(facade, refresh_interval_ms=60_000)
    qtbot.addWidget(panel)
    qtbot.waitUntil(lambda: panel.recovery_model.rowCount() == 1)
    panel.recovery_table.selectRow(0)
    assert panel.recovery_group.isVisibleTo(panel)
    assert not panel.recovery_resume_button.isEnabled()
    assert panel.recovery_restart_button.isEnabled()
    click(qtbot, panel.recovery_restart_button)
    qtbot.waitUntil(lambda: any(action[0] == "recovery" for action in facade.actions))
    assert facade.actions[-1] == ("recovery", "task-1", RecoveryAction.RESTART)
    panel.stop_refresh()

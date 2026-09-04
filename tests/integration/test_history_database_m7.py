from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from noxflow.adapters.database.gateway import SqliteDatabaseGateway
from noxflow.domain.queue import (
    ArtifactKind,
    ArtifactTask,
    ArtifactTaskId,
    ArtifactTaskState,
    Job,
    JobId,
    PlanSnapshot,
    ResourceClass,
)
from noxflow.ports.history import HistoryFilter

NOW = datetime(2026, 8, 13, 12, tzinfo=UTC)


def test_history_is_real_filtered_and_bounded_at_database(tmp_path: Path) -> None:
    gateway = SqliteDatabaseGateway(tmp_path / "history.sqlite3")
    assert gateway.migrate() == "0005_queue_technical_detail"
    try:
        for index in range(230):
            owner = Job(JobId(f"job-{index}"), f"source-{index}", f"Título {index}")
            kind = ArtifactKind.AUDIO if index % 2 else ArtifactKind.VIDEO
            task = ArtifactTask(
                ArtifactTaskId(f"task-{index}"),
                owner.id,
                PlanSnapshot.from_payload(kind, {"index": index}),
                resource_class=ResourceClass.NETWORK,
                queue_sequence=1,
            )
            gateway.create_job(owner, (task,))
            if index == 229:
                gateway.transition_task(
                    task.id,
                    expected=frozenset({ArtifactTaskState.PENDING}),
                    target=ArtifactTaskState.CANCELLED,
                    now=NOW,
                    error_message="cancelado pelo usuário",
                )

        page = gateway.list_history(HistoryFilter(), offset=100, limit=37)
        assert page.total == 230
        assert len(page.records) == 37
        assert page.offset == 100

        filtered = gateway.list_history(
            HistoryFilter(search="TÍTULO 229", artifact_type="audio", state="cancelled"),
            limit=10,
        )
        assert filtered.total == 1
        assert filtered.records[0].source == "source-229"
        assert filtered.records[0].result == "cancelado pelo usuário"
    finally:
        gateway.close()

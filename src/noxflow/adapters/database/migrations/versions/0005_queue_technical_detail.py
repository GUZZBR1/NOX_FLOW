"""Add technical_detail to artifact_tasks for detailed failure diagnostics."""

import sqlalchemy as sa
from alembic import op

revision = "0005_queue_technical_detail"
down_revision = "0004_m6_queue"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("artifact_tasks", sa.Column("technical_detail", sa.Text()))
    op.execute(
        "UPDATE schema_info SET schema_version = 5, "
        "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE schema_name = 'noxflow'"
    )


def downgrade() -> None:
    with op.batch_alter_table("artifact_tasks") as batch:
        batch.drop_column("technical_detail")
    op.execute(
        "UPDATE schema_info SET schema_version = 4, "
        "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ','now') WHERE schema_name = 'noxflow'"
    )

"""wakeups and workflow steps that wait for a satellite (#703)

Revision ID: d4a7c2e9f1b3
Revises: f30678c78baa
Create Date: 2026-12-30 12:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d4a7c2e9f1b3"
down_revision: str | None = "f30678c78baa"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("wakeups") as batch:
        batch.add_column(sa.Column("satellite", sa.String(length=32), nullable=True))
        batch.create_index("ix_wakeups_satellite", ["satellite"], unique=False)
    with op.batch_alter_table("workflow_run_steps") as batch:
        batch.add_column(sa.Column("waiting_for", sa.String(length=32), nullable=True))
        batch.add_column(sa.Column("waiting_until", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("workflow_run_steps") as batch:
        batch.drop_column("waiting_until")
        batch.drop_column("waiting_for")
    with op.batch_alter_table("wakeups") as batch:
        batch.drop_index("ix_wakeups_satellite")
        batch.drop_column("satellite")

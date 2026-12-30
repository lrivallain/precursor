"""agents and their runs on a satellite (#703, v3d)

Revision ID: e8b3d5a1c9f2
Revises: d4a7c2e9f1b3
Create Date: 2026-12-30 16:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e8b3d5a1c9f2"
down_revision: str | None = "d4a7c2e9f1b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLES = ("agent_sessions", "agent_runs")


def upgrade() -> None:
    for table in _TABLES:
        with op.batch_alter_table(table) as batch:
            batch.add_column(sa.Column("satellite", sa.String(length=32), nullable=True))
            batch.add_column(sa.Column("satellite_folder", sa.Text(), nullable=True))


def downgrade() -> None:
    for table in _TABLES:
        with op.batch_alter_table(table) as batch:
            batch.drop_column("satellite_folder")
            batch.drop_column("satellite")

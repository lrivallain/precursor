"""workflow steps that run on a satellite (#703, v3d)

Revision ID: f3c9a7e1d5b2
Revises: e8b3d5a1c9f2
Create Date: 2026-12-30 20:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f3c9a7e1d5b2"
down_revision: str | None = "e8b3d5a1c9f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("workflow_steps") as batch:
        batch.add_column(sa.Column("satellite", sa.String(length=32), nullable=True))
        batch.add_column(sa.Column("satellite_folder", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("workflow_steps") as batch:
        batch.drop_column("satellite_folder")
        batch.drop_column("satellite")

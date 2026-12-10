"""sub session turns

Turns started in each sub-session, summed over its tree for the per-tree budget
(``sub_sessions_max_tree_turns``).

Revision ID: d7a2e9c4b1f3
Revises: c8e4f1a2b3d5
Create Date: 2026-12-10 13:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "d7a2e9c4b1f3"
down_revision = "c8e4f1a2b3d5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "sub_sessions",
        sa.Column("turns", sa.Integer(), nullable=False, server_default="0"),
    )


def downgrade() -> None:
    with op.batch_alter_table("sub_sessions") as batch:
        batch.drop_column("turns")

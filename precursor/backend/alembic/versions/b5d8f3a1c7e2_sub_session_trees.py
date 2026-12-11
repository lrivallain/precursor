"""sub session trees

The turns ``send_to_session`` starts in a sub-session tree's root, which has no
``sub_sessions`` row of its own (``models/sub_session_tree.py``).

Revision ID: b5d8f3a1c7e2
Revises: a6c3e9d2f8b1
Create Date: 2026-12-11 20:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "b5d8f3a1c7e2"
down_revision = "a6c3e9d2f8b1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sub_session_trees",
        sa.Column("root_public_id", sa.String(length=36), nullable=False),
        sa.Column("root_turns", sa.Integer(), nullable=False, server_default="0"),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("(CURRENT_TIMESTAMP)"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("root_public_id"),
    )


def downgrade() -> None:
    op.drop_table("sub_session_trees")

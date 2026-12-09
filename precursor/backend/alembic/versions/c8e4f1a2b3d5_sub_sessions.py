"""sub sessions

A conversation spawned by another one through MCP, linked to its parent
(``models/sub_session.py``).

Revision ID: c8e4f1a2b3d5
Revises: b3f1c2d4e5a6
Create Date: 2026-12-09 16:30:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c8e4f1a2b3d5"
down_revision = "b3f1c2d4e5a6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sub_sessions",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("child_public_id", sa.String(length=36), nullable=False),
        sa.Column("child_kind", sa.String(length=8), nullable=False),
        sa.Column("parent_public_id", sa.String(length=36), nullable=True),
        sa.Column("parent_kind", sa.String(length=8), nullable=True),
        sa.Column("root_public_id", sa.String(length=36), nullable=False),
        sa.Column("depth", sa.Integer(), nullable=False),
        sa.Column("notify_parent", sa.Boolean(), nullable=False),
        sa.Column("state", sa.String(length=10), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=True),
        sa.Column("outcome", sa.String(length=12), nullable=True),
        sa.Column("handback_status", sa.String(length=10), nullable=True),
        sa.Column("approval_notified", sa.Boolean(), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("child_public_id"),
    )
    for column in ("parent_public_id", "root_public_id", "state", "handback_status"):
        op.create_index(op.f(f"ix_sub_sessions_{column}"), "sub_sessions", [column])


def downgrade() -> None:
    for column in ("parent_public_id", "root_public_id", "state", "handback_status"):
        op.drop_index(op.f(f"ix_sub_sessions_{column}"), table_name="sub_sessions")
    op.drop_table("sub_sessions")

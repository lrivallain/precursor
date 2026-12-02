"""workspace redirects

Revision ID: 4e5e868fafd5
Revises: 4cecb54fcf14
Create Date: 2026-12-02 15:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "4e5e868fafd5"
down_revision: str | None = "4cecb54fcf14"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "workspace_redirects",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("src_workspace_id", sa.Integer(), nullable=False),
        sa.Column("src_path", sa.Text(), nullable=False),
        sa.Column("dst_workspace_id", sa.Integer(), nullable=False),
        sa.Column("dst_path", sa.Text(), nullable=False),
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
        sa.ForeignKeyConstraint(["dst_workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["src_workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("src_workspace_id", "src_path", name="uq_workspace_redirect_src"),
    )
    op.create_index(
        "ix_workspace_redirect_dst",
        "workspace_redirects",
        ["dst_workspace_id", "dst_path"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_workspace_redirect_dst", table_name="workspace_redirects")
    op.drop_table("workspace_redirects")

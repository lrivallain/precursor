"""add the sign-in a user MCP server shares to user MCP servers

Empty lets Precursor decide (servers with the same client and authorization
server share one sign-in), ``own`` keeps the server's sign-in to itself, and a
server's id reuses that server's sign-in.

Revision ID: a7c2e4f6b8d1
Revises: e1f3a5c7b9d2
Create Date: 2026-12-31 11:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7c2e4f6b8d1"
down_revision: str | None = "e1f3a5c7b9d2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("mcp_servers", sa.Column("oauth_credential", sa.String(length=32), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("mcp_servers") as batch:
        batch.drop_column("oauth_credential")

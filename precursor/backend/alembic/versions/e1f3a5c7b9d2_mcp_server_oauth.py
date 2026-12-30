"""add OAuth sign-in fields to user MCP servers

Lets a user-defined streamable-HTTP MCP server sign in through Precursor's
browser OAuth flow with a client the user registered (client ID, optional
secret), the scopes and extra authorization parameters it needs, and an
authorization server to use when the server advertises none.

Revision ID: e1f3a5c7b9d2
Revises: e8b3d5a1c9f2
Create Date: 2026-12-30 15:00:00.000000

"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e1f3a5c7b9d2"
down_revision: str | None = "e8b3d5a1c9f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("mcp_servers", sa.Column("oauth_client_id", sa.String(length=255), nullable=True))
    op.add_column("mcp_servers", sa.Column("oauth_client_secret", sa.Text(), nullable=True))
    op.add_column("mcp_servers", sa.Column("oauth_scopes", sa.Text(), nullable=True))
    op.add_column(
        "mcp_servers",
        sa.Column("oauth_auth_params_json", sa.Text(), nullable=False, server_default="{}"),
    )
    op.add_column("mcp_servers", sa.Column("oauth_authorization_server", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("mcp_servers") as batch:
        batch.drop_column("oauth_authorization_server")
        batch.drop_column("oauth_auth_params_json")
        batch.drop_column("oauth_scopes")
        batch.drop_column("oauth_client_secret")
        batch.drop_column("oauth_client_id")

"""approval session tools

Adds ``tool_approvals.session_tools``: whether the turn that parked on the call
had the sub-session tools of Precursor's own server. A headless resume of that
turn keeps them; a later turn that took the conversation (a plugin's, a
schedule's) records its own (#677). Calls parked before this keep none.

Revision ID: 3462b59b5257
Revises: c7e1a4d9b2f6
Create Date: 2026-12-16 12:00:00.000000
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "3462b59b5257"
down_revision: str | None = "c7e1a4d9b2f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("tool_approvals") as batch:
        batch.add_column(
            sa.Column("session_tools", sa.Boolean(), nullable=False, server_default="0")
        )


def downgrade() -> None:
    with op.batch_alter_table("tool_approvals") as batch:
        batch.drop_column("session_tools")

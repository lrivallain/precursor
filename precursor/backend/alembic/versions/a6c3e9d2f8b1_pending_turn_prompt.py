"""pending turn prompt

The text a pending turn sends an agent, which keeps no stored messages
(``models/pending_turn.py``).

Revision ID: a6c3e9d2f8b1
Revises: e4b7c2a9d6f1
Create Date: 2026-12-11 16:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "a6c3e9d2f8b1"
down_revision = "e4b7c2a9d6f1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("pending_turns") as batch:
        batch.add_column(sa.Column("prompt", sa.Text(), nullable=True))


def downgrade() -> None:
    # An agent's pending turn can't be told without its text.
    op.execute("DELETE FROM pending_turns WHERE kind = 'agent'")
    with op.batch_alter_table("pending_turns") as batch:
        batch.drop_column("prompt")

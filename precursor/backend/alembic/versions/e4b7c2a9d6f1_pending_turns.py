"""pending turns

A headless turn owed to a conversation, stored with its user message so it
survives a restart (``models/pending_turn.py``). A sub-session report in flight
moves here from ``handback_status = 'delivering'``.

Revision ID: e4b7c2a9d6f1
Revises: d7a2e9c4b1f3
Create Date: 2026-12-11 10:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "e4b7c2a9d6f1"
down_revision = "d7a2e9c4b1f3"
branch_labels = None
depends_on = None

# A parent's latest stored report, for each kind of parent with a delivery in flight.
_CARRY = """
INSERT INTO pending_turns (kind, container_id, user_message_id, message_public_id, source, ref)
SELECT '{kind}', c.id, m.id, m.public_id, 'sub_session', c.public_id
FROM {table} c
JOIN messages m ON m.id = (
    SELECT MAX(n.id) FROM messages n
    -- The role is a native enum on PostgreSQL: compared as text.
    WHERE n.{column} = c.id AND n.kind = 'sub_session'
    AND lower(CAST(n.role AS TEXT)) = 'user'
)
WHERE c.public_id IN (
    SELECT parent_public_id FROM sub_sessions WHERE handback_status = 'delivering'
)
"""


def upgrade() -> None:
    op.create_table(
        "pending_turns",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=8), nullable=False),
        sa.Column("container_id", sa.Integer(), nullable=False),
        sa.Column("user_message_id", sa.Integer(), nullable=False),
        sa.Column("message_public_id", sa.String(length=64), nullable=False),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("ref", sa.String(length=36), nullable=True),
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
    )
    op.create_index("ix_pending_turns_container", "pending_turns", ["kind", "container_id"])
    op.create_index("ix_pending_turns_source", "pending_turns", ["source", "ref"])
    op.execute(_CARRY.format(kind="chat", table="chats", column="chat_id"))
    op.execute(_CARRY.format(kind="topic", table="topics", column="topic_id"))
    op.execute(
        "UPDATE sub_sessions SET handback_status = 'delivered' WHERE handback_status = 'delivering'"
    )


def downgrade() -> None:
    op.drop_index("ix_pending_turns_source", table_name="pending_turns")
    op.drop_index("ix_pending_turns_container", table_name="pending_turns")
    op.drop_table("pending_turns")

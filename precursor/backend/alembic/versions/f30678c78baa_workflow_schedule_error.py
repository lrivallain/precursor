"""workflow schedule error

Adds ``workflows.schedule_error``: why the last scheduled run didn't start (its
definition file, or a listed agent's, waits for a review, or couldn't be read),
cleared when a run starts. Kept apart from ``workflows.error``, the last run's
failure, which a retry is guided by.

Revision ID: f30678c78baa
Revises: 3462b59b5257
Create Date: 2026-12-24 12:58:59.547930
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "f30678c78baa"
down_revision = "3462b59b5257"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("workflows", sa.Column("schedule_error", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("workflows", "schedule_error")

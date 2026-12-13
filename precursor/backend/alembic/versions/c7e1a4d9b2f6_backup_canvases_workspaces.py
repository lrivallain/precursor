"""backup canvases and local workspaces

Adds ``workspaces.backup_enabled`` (an attached folder is zipped by the folder
backup only when ticked). Installs that already use the folder backup (turned on, or a folder set, or a run done) keep their
current behaviour: the new "canvases" and "local workspaces" toggles are stored
as off for them, and are on by default for everyone else.

Revision ID: c7e1a4d9b2f6
Revises: b5d8f3a1c7e2
Create Date: 2026-12-12 10:00:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "c7e1a4d9b2f6"
down_revision = "b5d8f3a1c7e2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("workspaces") as batch:
        batch.add_column(
            sa.Column("backup_enabled", sa.Boolean(), nullable=False, server_default=sa.false())
        )
    bind = op.get_bind()
    uses_backup = bind.execute(
        sa.text(
            "SELECT 1 FROM app_settings WHERE (key = 'backup_enabled' AND value = 'true')"
            " OR (key = 'backup_dir' AND value NOT IN ('null', '\"\"'))"
            " OR key = 'backup_last_run_at' LIMIT 1"
        )
    ).first()
    if uses_backup is None:
        return
    for key in ("backup_canvases", "backup_local_workspaces"):
        bind.execute(
            sa.text(
                "INSERT INTO app_settings (key, value) "
                "SELECT :key, 'false' WHERE NOT EXISTS "
                "(SELECT 1 FROM app_settings WHERE key = :key)"
            ),
            {"key": key},
        )


def downgrade() -> None:
    with op.batch_alter_table("workspaces") as batch:
        batch.drop_column("backup_enabled")
    op.get_bind().execute(
        sa.text(
            "DELETE FROM app_settings WHERE key IN ('backup_canvases', 'backup_local_workspaces')"
        )
    )

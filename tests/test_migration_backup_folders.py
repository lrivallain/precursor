"""Migration c7e1a4d9b2f6 (#616): installs that already back up keep their backup size.

The new "canvases" and "local workspaces" toggles are stored as off for an
install with backup settings, and left unset (on by default) for any other.
"""

from __future__ import annotations

import os
import tempfile

import sqlalchemy as sa

from tests.test_migrations import _alembic

_SETTING = "INSERT INTO app_settings (key, value) VALUES ('{key}', '{value}')"


def _migrate(seed: list[tuple[str, str]]) -> dict[str, str]:
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    engine = sa.create_engine(f"sqlite:///{db_path}")
    try:
        _alembic(db_path, "b5d8f3a1c7e2")
        with engine.begin() as conn:
            for key, value in seed:
                conn.execute(sa.text(_SETTING.format(key=key, value=value)))
        _alembic(db_path, "c7e1a4d9b2f6")
        with engine.begin() as conn:
            return dict(
                conn.execute(
                    sa.text("SELECT key, value FROM app_settings WHERE key LIKE 'backup_%'")
                ).all()
            )
    finally:
        engine.dispose()
        os.unlink(db_path)


def test_an_install_that_backs_up_keeps_the_new_toggles_off() -> None:
    stored = _migrate([("backup_enabled", "true"), ("backup_dir", '"/x"')])
    assert stored["backup_canvases"] == "false"
    assert stored["backup_local_workspaces"] == "false"


def test_an_install_without_backup_settings_gets_no_rows() -> None:
    stored = _migrate([])
    assert "backup_canvases" not in stored
    assert "backup_local_workspaces" not in stored


def test_an_install_that_only_saved_settings_with_backup_off_stays_on_by_default() -> None:
    stored = _migrate(
        [("backup_enabled", "false"), ("backup_dir", '""'), ("backup_retention", "7")]
    )
    assert "backup_canvases" not in stored
    assert "backup_local_workspaces" not in stored

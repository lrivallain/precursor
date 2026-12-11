"""Migration e4b7c2a9d6f1 (#587): a report delivery in flight becomes a pending turn.

Reports marked ``delivering`` are ``delivered`` after the upgrade; the parent's
turn on them stays owed as a ``pending_turns`` row on its latest stored report,
so a delivery the app stopped in before the upgrade is still recovered.
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

import sqlalchemy as sa

from tests.test_migrations import _alembic

_LINK = (
    "INSERT INTO sub_sessions (child_public_id, child_kind, parent_public_id, parent_kind,"
    " root_public_id, depth, notify_parent, state, handback_status, approval_notified, turns)"
    " VALUES ('{child}', 'chat', '{parent}', '{kind}', '{parent}', 1, 1, 'done', '{status}', 0, 1)"
)
_MESSAGE = (
    "INSERT INTO messages (public_id, {column}, role, content, kind)"
    " VALUES ('{public_id}', {container}, '{role}', 'x', {kind})"
)


def _seed(conn: sa.Connection) -> None:
    conn.execute(
        sa.text("INSERT INTO chats (id, public_id, title, slug) VALUES (1, 'C1', 'c', 'c1')")
    )
    conn.execute(
        sa.text("INSERT INTO chats (id, public_id, title, slug) VALUES (2, 'C2', 'c', 'c2')")
    )
    conn.execute(
        sa.text("INSERT INTO topics (id, public_id, title, slug) VALUES (1, 'T1', 't', 't1')")
    )
    messages = [
        ("chat_id", 1, "m1", "USER", "'sub_session'"),
        ("chat_id", 1, "m2", "ASSISTANT", "NULL"),
        ("chat_id", 1, "m3", "USER", "'sub_session'"),
        ("chat_id", 1, "m4", "USER", "NULL"),
        ("topic_id", 1, "m5", "USER", "'sub_session'"),
    ]
    for column, container, public_id, role, kind in messages:
        conn.execute(
            sa.text(
                _MESSAGE.format(
                    column=column, container=container, public_id=public_id, role=role, kind=kind
                )
            )
        )
    for child, parent, kind, status in [
        ("K1", "C1", "chat", "delivering"),
        ("K2", "C1", "chat", "delivering"),
        ("K3", "T1", "topic", "delivering"),
        # No stored report to run from: only settled.
        ("K4", "C2", "chat", "delivering"),
        ("K5", "C2", "chat", "pending"),
    ]:
        conn.execute(sa.text(_LINK.format(child=child, parent=parent, kind=kind, status=status)))


def test_a_delivery_in_flight_becomes_a_pending_turn() -> None:
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    engine = sa.create_engine(f"sqlite:///{db_path}")
    try:
        _alembic(db_path, "d7a2e9c4b1f3")
        with engine.begin() as conn:
            _seed(conn)
        _alembic(db_path, "e4b7c2a9d6f1")
        with engine.begin() as conn:
            ids = dict(conn.execute(sa.text("SELECT public_id, id FROM messages")).all())
            owed = set(
                conn.execute(
                    sa.text(
                        "SELECT kind, container_id, user_message_id, message_public_id, source, ref"
                        " FROM pending_turns"
                    )
                ).all()
            )
            statuses = dict(
                conn.execute(
                    sa.text("SELECT child_public_id, handback_status FROM sub_sessions")
                ).all()
            )
        assert owed == {
            ("chat", 1, ids["m3"], "m3", "sub_session", "C1"),
            ("topic", 1, ids["m5"], "m5", "sub_session", "T1"),
        }
        assert statuses == {
            "K1": "delivered",
            "K2": "delivered",
            "K3": "delivered",
            "K4": "delivered",
            "K5": "pending",
        }
    finally:
        engine.dispose()
        os.unlink(db_path)


def _downgrade(db_path: str, revision: str) -> None:
    env = {**os.environ, "PRECURSOR_DATABASE_URL": f"sqlite+aiosqlite:///{db_path}"}
    done = subprocess.run(
        [sys.executable, "-m", "alembic", "downgrade", revision],
        cwd=Path(__file__).resolve().parents[1],
        env=env,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr


def test_an_agents_notice_keeps_its_text_and_goes_on_downgrade() -> None:
    """Migration a6c3e9d2f8b1: an agent's pending turn holds the text it is sent."""
    fd, db_path = tempfile.mkstemp(suffix=".db")
    os.close(fd)
    engine = sa.create_engine(f"sqlite:///{db_path}")
    insert = (
        "INSERT INTO pending_turns (kind, container_id, user_message_id, message_public_id,"
        " source, ref{extra}) VALUES ('{kind}', 1, {message}, '{public_id}', 'sub_session',"
        " 'P'{value})"
    )
    try:
        _alembic(db_path, "e4b7c2a9d6f1")
        with engine.begin() as conn:
            conn.execute(
                sa.text(insert.format(extra="", kind="chat", message=7, public_id="m7", value=""))
            )
        _alembic(db_path, "a6c3e9d2f8b1")
        with engine.begin() as conn:
            conn.execute(
                sa.text(
                    insert.format(
                        extra=", prompt", kind="agent", message=0, public_id="n1", value=", 'hi'"
                    )
                )
            )
            rows = set(conn.execute(sa.text("SELECT kind, prompt FROM pending_turns")).all())
        assert rows == {("chat", None), ("agent", "hi")}
        _downgrade(db_path, "e4b7c2a9d6f1")
        with engine.begin() as conn:
            kinds = list(conn.execute(sa.text("SELECT kind FROM pending_turns")).scalars())
            columns = {c["name"] for c in sa.inspect(conn).get_columns("pending_turns")}
        assert kinds == ["chat"] and "prompt" not in columns
    finally:
        engine.dispose()
        os.unlink(db_path)

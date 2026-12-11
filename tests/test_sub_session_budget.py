"""The turn budget of a sub-session tree (#579): ``sub_sessions_max_tree_turns``.

Every spawn, every send to a child and every send to the tree's root (#587)
counts one turn on the tree; once the tree's turns are spent, further ones are
refused with the setting's name. Report turns aren't counted.
"""

from __future__ import annotations

import pytest
from sqlalchemy import func, select

from precursor.backend.db import SessionLocal
from precursor.backend.models import Chat
from precursor.backend.routers import sessions as routes
from precursor.backend.schemas.sub_session import SubSessionSend, SubSessionSpawn
from precursor.backend.services.sub_session_settings import (
    resolve_sub_session_limits,
    resolve_sub_session_settings,
)
from precursor.backend.services.sub_sessions import budget
from precursor.backend.services.sub_sessions import spawn as svc
from precursor.backend.services.sub_sessions.common import MESSAGE_KIND_SUB_SESSION, SubSessionError
from tests.sub_session_helpers import (  # noqa: F401 (fixtures)
    Turn,
    _clean,
    _drain,
    _limit,
    _parent_chat,
    _parents_are_mid_turn,
    _spawn,
    turns_fixture,
)


async def _used(root: str) -> int:
    async with SessionLocal() as session:
        return await budget.used(session, root)


async def _send(public_id: str) -> None:
    async with SessionLocal() as session:
        await svc.send(session, public_id, "again")


async def _chats() -> int:
    async with SessionLocal() as session:
        return int((await session.execute(select(func.count(Chat.id)))).scalar_one())


async def test_the_budget_defaults_to_30_and_is_bounded() -> None:
    async with SessionLocal() as session:
        assert (await resolve_sub_session_settings(session))["sub_sessions_max_tree_turns"] == 30
    await _limit("sub_sessions_max_tree_turns", 9000)
    async with SessionLocal() as session:
        assert (await resolve_sub_session_limits(session)).max_tree_turns == 500


async def test_spawns_and_sends_spend_the_trees_turns(turns: list[Turn]) -> None:
    await _limit("sub_sessions_max_tree_turns", 3)
    _root_id, root = await _parent_chat()
    first = await _spawn(root, "one")
    await _spawn(root, "two")
    await _drain()
    await _send(first)
    await _drain()
    assert await _used(root) == 3
    before = await _chats()
    with pytest.raises(SubSessionError, match="sub_sessions_max_tree_turns"):
        await _spawn(root, "three")
    with pytest.raises(SubSessionError, match="sub_sessions_max_tree_turns"):
        await _send(first)
    # Refused before anything was created or started.
    assert await _chats() == before
    assert len([t for t in turns if t[3] != MESSAGE_KIND_SUB_SESSION]) == 3


async def test_a_grandchild_spends_its_roots_budget(turns: list[Turn]) -> None:
    await _limit("sub_sessions_max_tree_turns", 2)
    _root_id, root = await _parent_chat()
    child = await _spawn(root)
    await _spawn(child, "deeper")
    await _drain()
    assert await _used(root) == 2
    with pytest.raises(SubSessionError, match="sub_sessions_max_tree_turns"):
        await _spawn(child, "deeper still")
    # Another tree has its own budget.
    _other_id, other = await _parent_chat("Other")
    await _spawn(other)


async def test_report_turns_and_sends_outside_a_tree_are_free(turns: list[Turn]) -> None:
    await _limit("sub_sessions_max_tree_turns", 1)
    _root_id, root = await _parent_chat()
    await _spawn(root)
    await _drain()
    # The child's report ran a turn in the parent: not counted.
    assert any(t[3] == MESSAGE_KIND_SUB_SESSION for t in turns)
    assert await _used(root) == 1
    # A conversation that heads no tree has no budget to spend.
    _lone_id, lone = await _parent_chat("Lone")
    await _send(lone)
    await _drain()
    await _send(lone)
    await _drain()
    assert await _used(lone) == 0


async def test_sends_to_the_root_spend_its_trees_turns(turns: list[Turn]) -> None:
    await _limit("sub_sessions_max_tree_turns", 3)
    _root_id, root = await _parent_chat()
    await _spawn(root)
    await _drain()
    await _send(root)
    await _drain()
    assert await _used(root) == 2
    async with SessionLocal() as session:
        sent = await routes.send_to_session(root, SubSessionSend(content="more"), session)
    assert sent["tree_turns_left"] == 0
    await _drain()
    ran = len(turns)
    with pytest.raises(SubSessionError, match="sub_sessions_max_tree_turns"):
        await _send(root)
    assert len(turns) == ran  # refused before its turn started
    # The root's own spend can't be used to dodge its children's limit either.
    with pytest.raises(SubSessionError, match="sub_sessions_max_tree_turns"):
        await _spawn(root, "another")


async def test_spawn_and_send_responses_say_what_is_left(turns: list[Turn]) -> None:
    await _limit("sub_sessions_max_tree_turns", 5)
    _root_id, root = await _parent_chat()
    async with SessionLocal() as session:
        spawned = await routes.spawn_session(
            SubSessionSpawn(kind="chat", prompt="go", parent_conversation_id=root), session
        )
    assert spawned["tree_turns_left"] == 4
    await _drain()
    async with SessionLocal() as session:
        sent = await routes.send_to_session(
            spawned["conversation_id"], SubSessionSend(content="more"), session
        )
    assert sent["tree_turns_left"] == 3
    await _drain()
    async with SessionLocal() as session:
        # The root heads the tree: its status reads the same balance.
        assert (await routes.session_status(root, session))["tree_turns_left"] == 3
    _lone_id, lone = await _parent_chat("Lone")
    async with SessionLocal() as session:
        outside = await routes.send_to_session(lone, SubSessionSend(content="hi"), session)
    assert outside["tree_turns_left"] is None


async def test_a_deleted_child_keeps_its_turns_on_the_books() -> None:
    from sqlalchemy import delete

    from precursor.backend.services.sub_sessions import queue
    from tests.sub_session_helpers import _link, _row

    await _limit("sub_sessions_max_tree_turns", 3)
    _root_id, root = await _parent_chat()
    _started_id, started = await _parent_chat("Started")
    _queued_id, queued = await _parent_chat("Queued")
    async with SessionLocal() as session:
        session.add(_link(started, root, turns=1))
        session.add(_link(queued, root, state="queued", prompt="later", turns=2))
        await session.execute(delete(Chat).where(Chat.public_id.in_((started, queued))))
        await session.commit()
    await queue.settle_orphans()
    await queue.start_queued()
    # Ended, not dropped: the tree's turns stay spent.
    for child in (started, queued):
        row = await _row(child)
        assert (row.state, row.outcome, row.handback_status) == ("done", "cancelled", "skipped")
    assert await _used(root) == 3
    with pytest.raises(SubSessionError, match="sub_sessions_max_tree_turns"):
        await _spawn(root, "more")

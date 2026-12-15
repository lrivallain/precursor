"""Run slots and reservations of sub-session turns (#579).

Every turn the sub-session tools start holds a run slot (hand-backs and sends
outside a tree included, each conversation counted once), and none starts while
another turn holds its conversation.
"""

from __future__ import annotations

import asyncio

import pytest

from precursor.backend.db import SessionLocal
from precursor.backend.models import AgentSession, SubSession, ToolApproval
from precursor.backend.services import turn_lifecycle
from precursor.backend.services.sub_sessions import handback, queue, runner
from precursor.backend.services.sub_sessions import spawn as svc
from precursor.backend.services.sub_sessions.common import (
    MESSAGE_KIND_SUB_SESSION,
    SubSessionError,
    load,
    mark_dispatched,
)
from tests.sub_session_helpers import (  # noqa: F401 (fixtures)
    Turn,
    _clean,
    _drain,
    _hold_turns,
    _limit,
    _link,
    _parent_chat,
    _parents_are_mid_turn,
    _report_pending_on_busy_parent,
    _row,
    _spawn,
    turns_fixture,
)


async def _running() -> int:
    async with SessionLocal() as session:
        return await svc.running_count(session)


async def _send(public_id: str, content: str = "again") -> None:
    async with SessionLocal() as session:
        await svc.send(session, public_id, content)


async def test_a_child_and_its_own_turn_count_once(monkeypatch: pytest.MonkeyPatch) -> None:
    release = _hold_turns(monkeypatch)
    await _spawn(None)
    await asyncio.sleep(0)
    assert await _running() == 1
    release.set()
    await _drain()
    assert await _running() == 0


async def test_start_queued_skips_a_child_the_user_is_talking_to(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _limit("sub_sessions_max_running", 1)
    release = _hold_turns(monkeypatch)
    await _spawn(None, "first")
    second = await _spawn(None, "second")
    assert (await _row(second)).state == "queued"
    async with SessionLocal() as session:
        conv = await load(session, second)
    assert conv is not None
    with turn_lifecycle.reserved("chat", conv.id):
        release.set()
        await _drain()
        # The first one's slot is free, but the user's turn holds the second.
        assert (await _row(second)).state == "queued"
    assert await queue.start_queued() == 1
    await _drain()
    assert (await _row(second)).state == "done"


async def test_a_send_is_busy_while_the_user_starts_a_turn_there(turns: list[Turn]) -> None:
    child = await _spawn(None)
    await _drain()
    async with SessionLocal() as session:
        conv = await load(session, child)
    assert conv is not None
    with turn_lifecycle.reserved("chat", conv.id), pytest.raises(SubSessionError, match="busy"):
        await _send(child)
    assert len(turns) == 1


async def test_a_report_waits_while_the_parent_is_held(
    turns: list[Turn], monkeypatch: pytest.MonkeyPatch
) -> None:
    parent, child = await _report_pending_on_busy_parent(monkeypatch)
    monkeypatch.setattr("precursor.backend.services.events._live_streams", {})
    async with SessionLocal() as session:
        conv = await load(session, parent)
    assert conv is not None
    with turn_lifecycle.reserved("chat", conv.id):
        assert not await handback.deliver(parent)
    assert (await _row(child)).handback_status == "pending"
    assert await handback.deliver(parent)


async def test_sends_outside_a_tree_share_the_running_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _limit("sub_sessions_max_running", 1)
    release = _hold_turns(monkeypatch)
    _a_id, a = await _parent_chat("A")
    _b_id, b = await _parent_chat("B")
    await asyncio.gather(_send(a), _send(b), return_exceptions=True)
    assert await _running() == 1
    with pytest.raises(SubSessionError, match="sub_sessions_max_running"):
        await _send(b)
    release.set()


async def test_a_hand_back_turn_holds_a_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    await _limit("sub_sessions_max_running", 1)
    parent, child = await _report_pending_on_busy_parent(monkeypatch)
    monkeypatch.setattr("precursor.backend.services.events._live_streams", {})
    release = _hold_turns(monkeypatch)
    assert await handback.deliver(parent)
    assert (await _row(child)).state == "done"
    # Only the parent's hand-back turn runs, and it takes the one slot.
    assert await _running() == 1
    _other_id, other = await _parent_chat("Other")
    queued = await _spawn(other)
    assert (await _row(queued)).state == "queued"
    release.set()


async def test_a_report_is_delivered_even_when_parked_children_hold_every_slot(
    turns: list[Turn],
) -> None:
    await _limit("sub_sessions_max_running", 1)
    _parent_id, parent = await _parent_chat()
    parked_id, parked = await _parent_chat("Parked")
    _done_id, done = await _parent_chat("Done")
    async with SessionLocal() as session:
        session.add(_link(parked, parent, outcome=queue.PARKED))
        session.add(ToolApproval(chat_id=parked_id, tool_call_id="c1", tool_name="x__y"))
        session.add(_link(done, parent, state="done", outcome="idle", handback_status="pending"))
        await session.commit()
    assert await _running() == 1
    # Refusing it would deadlock: the parked child waits on the user, not on a slot.
    assert await handback.deliver(parent)
    await _drain()
    assert [t[3] for t in turns] == [MESSAGE_KIND_SUB_SESSION]


async def test_an_agent_sent_a_turn_holds_a_slot_until_its_run_rests() -> None:
    from tests.test_agents import _make_agent

    agent_id = await _make_agent(task_prompt="x", status="idle")
    async with SessionLocal() as session:
        agent = await session.get(AgentSession, agent_id)
        assert agent is not None
        public_id = agent.public_id
    runner._AGENTS.add(public_id)
    mark_dispatched(public_id)
    assert await _running() == 1
    runner.agent_rested(public_id)
    assert await _running() == 0


async def test_an_agent_whose_run_rested_unseen_frees_its_slot() -> None:
    from tests.test_agents import _make_agent

    agent_id = await _make_agent(task_prompt="x", status="idle")
    async with SessionLocal() as session:
        agent = await session.get(AgentSession, agent_id)
        assert agent is not None
        runner._AGENTS.add(agent.public_id)
    # Never dispatched and at rest: the completion seam was missed.
    assert await _running() == 0
    assert agent.public_id not in runner._AGENTS


async def test_a_queued_child_holds_no_slot(monkeypatch: pytest.MonkeyPatch) -> None:
    await _limit("sub_sessions_max_running", 1)
    release = _hold_turns(monkeypatch)
    await _spawn(None, "first")
    second = await _spawn(None, "second")
    async with SessionLocal() as session:
        row = await session.get(SubSession, (await _row(second)).id)
        assert row is not None and row.state == "queued"
    assert await _running() == 1
    release.set()


async def test_a_slot_freed_by_a_send_outside_a_tree_is_reused_at_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _limit("sub_sessions_max_running", 1)
    release = _hold_turns(monkeypatch)
    _root_id, root = await _parent_chat("Root")
    await _send(root)
    queued = await _spawn(None, "next")
    assert (await _row(queued)).state == "queued"
    release.set()
    await _drain()
    # No ticker pass: the send's end started it.
    assert (await _row(queued)).state == "done"


async def test_a_turn_reporting_back_no_longer_holds_its_conversation(
    monkeypatch: pytest.MonkeyPatch, turns: list[Turn]
) -> None:
    seen: list[bool] = []
    held: list[bool] = []
    rested = handback.after_rest
    record = handback.record_rest
    child: list[str] = []

    async def record_spy(public_id: str, outcome: str) -> handback.Rest:
        async with SessionLocal() as session:
            conv = await load(session, public_id)
        assert conv is not None
        held.append(turn_lifecycle.is_busy(conv.kind, conv.id))
        return await record(public_id, outcome)

    async def spy(rest: handback.Rest) -> None:
        async with SessionLocal() as session:
            conv = await load(session, child[0])
        assert conv is not None
        seen.append(turn_lifecycle.is_busy(conv.kind, conv.id))
        # Recorded before the conversation was let go.
        assert (await _row(child[0])).state == "done"
        await rested(rest)

    monkeypatch.setattr(handback, "after_rest", spy)
    monkeypatch.setattr(handback, "record_rest", record_spy)
    child.append(await _spawn(None))
    await _drain()
    # stream.ended is out: a message the user sends now starts a turn.
    assert seen == [False]
    # Recorded while the turn still held it.
    assert held == [True]


async def test_a_stop_while_the_turn_records_its_end_still_records_it(
    monkeypatch: pytest.MonkeyPatch, turns: list[Turn]
) -> None:
    recording, release = asyncio.Event(), asyncio.Event()
    settle = runner._settle

    async def slow_settle(kind: str, row_id: int, user_message_id: int | None) -> None:
        recording.set()
        await release.wait()
        await settle(kind, row_id, user_message_id)  # type: ignore[arg-type]

    monkeypatch.setattr(runner, "_settle", slow_settle)
    child = await _spawn(None)
    await asyncio.wait_for(recording.wait(), 5)
    async with SessionLocal() as session:
        conv = await load(session, child)
    assert conv is not None
    # Two Stops (another window, a cascade): neither cancels the record itself.
    first = asyncio.create_task(turn_lifecycle.cancel_running_turns(conv.kind, conv.id))
    await asyncio.sleep(0.01)
    second = asyncio.create_task(turn_lifecycle.cancel_running_turns(conv.kind, conv.id))
    await asyncio.sleep(0.01)
    release.set()
    await asyncio.gather(first, second)
    await _drain()
    row = await _row(child)
    # The turn had ended: a Stop meanwhile doesn't leave it to be swept as failed.
    assert (row.state, row.outcome) == ("done", "idle")


async def test_a_send_that_must_not_queue_is_refused_at_capacity(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _limit("sub_sessions_max_running", 1)
    release = _hold_turns(monkeypatch)
    child = await _spawn(None)
    release.set()
    await _drain()
    release = _hold_turns(monkeypatch)
    _other_id, other = await _parent_chat("Other")
    await _send(other)
    assert await _running() == 1
    async with SessionLocal() as session:
        with pytest.raises(SubSessionError, match="sub_sessions_max_running"):
            await svc.send(session, child, "again", queue=False)
    assert (await _row(child)).state == "done"
    release.set()
    await _drain()

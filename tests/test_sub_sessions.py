"""MCP sub-sessions (#575): spawn, limits, hand-back, queue and the headless tool set."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, select

from precursor.backend.db import SessionLocal, init_db
from precursor.backend.models import (
    AgentSession,
    Chat,
    Message,
    MessageRole,
    SubSession,
    ToolApproval,
    Topic,
)
from precursor.backend.services import events
from precursor.backend.services.setting_rows import delete_setting, store_setting
from precursor.backend.services.sub_session_settings import LIMITS
from precursor.backend.services.sub_session_ticker import SubSessionTicker
from precursor.backend.services.sub_sessions import common, handback, queue, runner
from precursor.backend.services.sub_sessions import spawn as svc
from precursor.backend.services.sub_sessions import status as status_svc
from precursor.backend.services.sub_sessions.common import (
    MESSAGE_KIND_SUB_SESSION,
    SubSessionError,
    load,
)
from precursor.backend.services.turn import SESSION_TOOLS, TurnResult, _headless_precursor_tools

Turn = tuple[str, int, str, str | None]


@pytest.fixture(autouse=True)
def _parents_are_mid_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    """A parent spawns from inside its own turn; the fakes here run no real turn."""

    async def working(_session: Any, _conv: Any) -> bool:
        return True

    monkeypatch.setattr(svc, "is_working", working)


@pytest.fixture(autouse=True)
async def _clean() -> AsyncIterator[None]:
    # Another test's app shutdown in this worker leaves the runner stopping.
    runner.resume()
    await init_db()
    async with SessionLocal() as session:
        await session.execute(delete(SubSession))
        for key in LIMITS:
            await delete_setting(session, key)
        await session.commit()
    yield
    await _drain()
    runner.resume()
    async with SessionLocal() as session:
        for key in LIMITS:
            await delete_setting(session, key)
        await session.commit()


async def _limit(key: str, value: int) -> None:
    async with SessionLocal() as session:
        await store_setting(session, key, value)
        await session.commit()


async def _drain() -> None:
    """Wait for every turn the runner started, including the hand-backs they start."""
    for _ in range(10):
        pending = [t for t in runner._TASKS if not t.done()]
        if not pending:
            return
        await asyncio.gather(*pending, return_exceptions=True)


@pytest.fixture
def turns(monkeypatch: pytest.MonkeyPatch) -> list[Turn]:
    """Fake headless turns: each records itself and writes an assistant reply."""
    started: list[Turn] = []

    async def fake_turn(kind: str, container_id: int, prompt: str, **kw: Any) -> TurnResult:
        started.append((kind, container_id, prompt, kw.get("message_kind")))
        column = "topic_id" if kind == "topic" else "chat_id"
        async with SessionLocal() as session:
            session.add(Message(**{column: container_id}, role=MessageRole.USER, content=prompt))
            session.add(
                Message(
                    **{column: container_id}, role=MessageRole.ASSISTANT, content=f"done: {prompt}"
                )
            )
            await session.commit()
        return TurnResult()

    monkeypatch.setattr("precursor.backend.services.turn.run_container_turn", fake_turn)
    return started


async def _parent_chat(title: str = "Parent") -> tuple[int, str]:
    async with SessionLocal() as session:
        chat = Chat(title=title, slug=f"p-{datetime.now(UTC).timestamp()}")
        session.add(chat)
        await session.commit()
        return chat.id, chat.public_id


async def _row(public_id: str) -> SubSession:
    async with SessionLocal() as session:
        row = (
            await session.execute(select(SubSession).where(SubSession.child_public_id == public_id))
        ).scalar_one()
        session.expunge(row)
        return row


async def _spawn(parent: str | None, prompt: str = "Summarise X", **kw: Any) -> str:
    async with SessionLocal() as session:
        conv, _row = await svc.spawn(
            session, kind=kw.pop("kind", "chat"), prompt=prompt, parent_public_id=parent, **kw
        )
        return conv.public_id


def _hold_turns(monkeypatch: pytest.MonkeyPatch) -> asyncio.Event:
    """Fake turns that run until the returned event is set."""
    release = asyncio.Event()

    async def held(*_a: Any, **_kw: Any) -> TurnResult:
        await release.wait()
        return TurnResult()

    monkeypatch.setattr("precursor.backend.services.turn.run_container_turn", held)
    return release


def _link(child: str, parent: str, *, kind: str = "chat", **fields: Any) -> SubSession:
    """A started link from a chat ``parent`` to ``child``."""
    return SubSession(
        child_public_id=child,
        child_kind=kind,
        parent_public_id=parent,
        parent_kind="chat",
        root_public_id=parent,
        state="started",
        **fields,
    )


async def _report_pending_on_busy_parent(monkeypatch: pytest.MonkeyPatch) -> tuple[str, str]:
    """A child that finished while its parent was streaming: its report waits."""
    parent_id, parent = await _parent_chat()
    monkeypatch.setattr(events, "_live_streams", {("chat", parent_id): 1})
    child = await _spawn(parent)
    await _drain()
    assert (await _row(child)).handback_status == "pending"
    return parent, child


async def _agent_child(parent: str, **agent: Any) -> tuple[int, str]:
    """An agent linked as a started child of ``parent``: its id and public id."""
    from tests.test_agents import _make_agent

    agent_id = await _make_agent(**agent)
    async with SessionLocal() as session:
        row = await session.get(AgentSession, agent_id)
        assert row is not None
        session.add(_link(row.public_id, parent, kind="agent"))
        await session.commit()
        return agent_id, row.public_id


async def test_spawned_child_runs_and_reports_back_to_its_parent(turns: list[Turn]) -> None:
    parent_id, parent = await _parent_chat()
    child = await _spawn(parent, title="Research")
    await _drain()

    row = await _row(child)
    assert (row.depth, row.root_public_id, row.parent_kind) == (1, parent, "chat")
    assert (row.state, row.outcome, row.handback_status) == ("done", "idle", "delivered")
    assert turns[0][2] == "Summarise X"
    kind, container_id, notice, message_kind = turns[1]
    assert (kind, container_id, message_kind) == ("chat", parent_id, MESSAGE_KIND_SUB_SESSION)
    assert "**Research**" in notice and "finished (idle)" in notice
    assert "done: Summarise X" in notice


async def test_a_child_spawned_without_notice_does_not_wake_its_parent(turns: list[Turn]) -> None:
    _parent_id, parent = await _parent_chat()
    child = await _spawn(parent, notify_parent=False)
    await _drain()

    assert len(turns) == 1
    assert (await _row(child)).handback_status == "skipped"


async def test_a_busy_parent_gets_its_notice_from_the_ticker_once_free(
    turns: list[Turn], monkeypatch: pytest.MonkeyPatch
) -> None:
    _parent, child = await _report_pending_on_busy_parent(monkeypatch)
    assert len(turns) == 1

    monkeypatch.setattr(events, "_live_streams", {})
    await SubSessionTicker().run_once()
    await SubSessionTicker().run_once()
    await _drain()
    assert (await _row(child)).handback_status == "delivered"
    assert [t[3] for t in turns] == [None, MESSAGE_KIND_SUB_SESSION]


async def test_depth_limit_refuses_a_grandchild(turns: list[Turn]) -> None:
    await _limit("sub_sessions_max_depth", 1)
    _parent_id, parent = await _parent_chat()
    child = await _spawn(parent)
    with pytest.raises(SubSessionError, match="sub_sessions_max_depth"):
        await _spawn(child)


async def test_children_limit_refuses_while_children_work(monkeypatch: pytest.MonkeyPatch) -> None:
    await _limit("sub_sessions_max_children", 1)
    release = _hold_turns(monkeypatch)
    _parent_id, parent = await _parent_chat()
    child = await _spawn(parent)
    with pytest.raises(SubSessionError, match="sub_sessions_max_children"):
        await _spawn(parent)

    async with SessionLocal() as session:
        with pytest.raises(SubSessionError, match="busy"):
            await svc.send(session, child, "more")
    release.set()


async def test_spawns_past_the_running_limit_queue_then_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _limit("sub_sessions_max_running", 1)
    release = asyncio.Event()
    started: list[str] = []

    async def slow_turn(_kind: str, _id: int, prompt: str, **_kw: Any) -> TurnResult:
        started.append(prompt)
        await release.wait()
        return TurnResult()

    monkeypatch.setattr("precursor.backend.services.turn.run_container_turn", slow_turn)
    first = await _spawn(None, "first")
    second = await _spawn(None, "second")
    await asyncio.sleep(0)
    assert (await _row(second)).state == "queued"
    async with SessionLocal() as session:
        conv = await load(session, second)
        assert conv is not None
        assert (await status_svc.describe(session, conv))["status"] == "queued"
    assert started == ["first"]

    release.set()
    await _drain()
    assert started == ["first", "second"]
    assert (await _row(first)).state == "done"
    assert (await _row(second)).state == "done"


async def test_read_returns_only_messages_after_the_cursor(turns: list[Turn]) -> None:
    child = await _spawn(None, "one")
    await _drain()
    async with SessionLocal() as session:
        first = await status_svc.read(session, child, None, 20)
        assert [m["role"] for m in first["messages"]] == ["user", "assistant"]
        _conv, _row, cursor = await svc.send(session, child, "two")
    await _drain()
    async with SessionLocal() as session:
        later = await status_svc.read(session, child, cursor, 20)
    assert [m["content"] for m in later["messages"]] == ["two", "done: two"]
    assert later["next_cursor"] > cursor


async def test_cancel_cascades_and_tells_nobody(monkeypatch: pytest.MonkeyPatch) -> None:
    await _limit("sub_sessions_max_running", 1)
    started: list[str] = []
    never = asyncio.Event()

    async def blocking(_kind: str, _id: int, prompt: str, **_kw: Any) -> TurnResult:
        started.append(prompt)
        await never.wait()
        return TurnResult()

    monkeypatch.setattr("precursor.backend.services.turn.run_container_turn", blocking)
    _parent_id, parent = await _parent_chat()
    child = await _spawn(parent, "child")
    grandchild = await _spawn(child, "grandchild")
    assert (await _row(grandchild)).state == "queued"

    async with SessionLocal() as session:
        cancelled = await svc.cancel(session, child)
    await _drain()

    assert cancelled == [child]
    assert (await _row(child)).outcome == "cancelled"
    assert (await _row(child)).handback_status == "skipped"
    assert (await _row(grandchild)).outcome == "cancelled"
    assert started == ["child"]


async def test_a_failed_turn_reports_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[str | None] = []

    async def failing(_kind: str, _id: int, prompt: str, **kw: Any) -> TurnResult:
        calls.append(kw.get("message_kind"))
        if kw.get("message_kind") is None:
            raise RuntimeError("provider down")
        return TurnResult()

    monkeypatch.setattr("precursor.backend.services.turn.run_container_turn", failing)
    _parent_id, parent = await _parent_chat()
    child = await _spawn(parent)
    await _drain()
    assert (await _row(child)).outcome == "failed"
    assert calls == [None, MESSAGE_KIND_SUB_SESSION]


async def test_a_turn_lost_to_a_restart_is_settled_as_failed() -> None:
    _parent_id, parent = await _parent_chat()
    _child_id, child = await _parent_chat("Child")
    async with SessionLocal() as session:
        session.add(_link(child, parent, updated_at=datetime.now(UTC) - timedelta(minutes=5)))
        await session.commit()
    assert await queue.settle_orphans() == [(child, "failed")]


async def test_an_agent_child_reports_through_the_completion_seam(turns: list[Turn]) -> None:
    from tests.test_agents import _current_run_id

    parent_id, parent = await _parent_chat()
    agent_id, _ = await _agent_child(
        parent, task_prompt="x", status="idle", result_summary="Agent answer"
    )
    run_id = await _current_run_id(agent_id)
    assert run_id is not None

    await handback.on_agent_run_rest(run_id)
    await _drain()
    assert turns[-1][1] == parent_id
    assert "Agent answer" in turns[-1][2]


async def test_a_child_parked_on_an_approval_tells_its_parent_then_its_outcome(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    notices: list[str] = []

    async def parking(kind: str, container_id: int, prompt: str, **kw: Any) -> TurnResult:
        if kw.get("message_kind") == MESSAGE_KIND_SUB_SESSION:
            notices.append(prompt)
            return TurnResult()
        async with SessionLocal() as session:
            session.add(ToolApproval(chat_id=container_id, tool_call_id="c1", tool_name="x__y"))
            await session.commit()
        return TurnResult(awaiting_approval=True)

    monkeypatch.setattr("precursor.backend.services.turn.run_container_turn", parking)
    _parent_id, parent = await _parent_chat()
    child = await _spawn(parent, title="Deploy")
    await _drain()

    row = await _row(child)
    assert (row.state, row.outcome) == ("started", queue.PARKED)
    assert len(notices) == 1 and "approval" in notices[0]
    # Still parked: the ticker neither repeats the notice nor settles the child.
    await SubSessionTicker().run_once()
    await _drain()
    assert len(notices) == 1 and (await _row(child)).state == "started"

    # The user answers; the resumed turn (outside the runner) has ended.
    async with SessionLocal() as session:
        approval = (await session.execute(select(ToolApproval))).scalars().all()[-1]
        approval.status = "approved"
        approval.decided_at = datetime.now(UTC) - timedelta(minutes=1)
        approval.executed = True
        await session.commit()
    await SubSessionTicker().run_once()
    await _drain()
    row = await _row(child)
    assert (row.state, row.outcome, row.handback_status) == ("done", "idle", "delivered")
    assert len(notices) == 2 and "**Deploy**" in notices[1] and "finished (idle)" in notices[1]


async def test_an_agent_waiting_for_approval_tells_its_parent_once(turns: list[Turn]) -> None:
    _parent_id, parent = await _parent_chat()
    await _agent_child(parent, task_prompt="x", status="needs_approval")

    await SubSessionTicker().run_once()
    await SubSessionTicker().run_once()
    await _drain()
    notices = [t for t in turns if t[3] == MESSAGE_KIND_SUB_SESSION]
    assert len(notices) == 1
    assert "approval" in notices[0][2]


@pytest.mark.parametrize(
    ("setup", "runner_turn", "expected"),
    [
        (lambda parent, child: parent, True, True),  # has a child
        (lambda parent, child: child, True, True),  # a child under the depth limit
        (lambda parent, child: child, False, False),  # same child, a scheduled turn
        (lambda parent, child: "", True, False),  # a conversation outside any tree
    ],
)
async def test_headless_turns_keep_the_session_tools_only_inside_a_tree(
    turns: list[Turn], setup: Callable[[str, str], str], runner_turn: bool, expected: bool
) -> None:
    _parent_id, parent = await _parent_chat()
    child = await _spawn(parent)
    _other_id, other = await _parent_chat("Unrelated")
    target = setup(parent, child) or other
    async with SessionLocal() as session:
        conv = await load(session, target)
        assert conv is not None and isinstance(conv.row, Chat | Topic)
        allowed = await _headless_precursor_tools(session, conv.row, sub_session=runner_turn)
    assert (allowed >= SESSION_TOOLS) is expected
    assert "post_message" not in allowed


async def test_a_child_spawned_without_a_parent_never_delegates(turns: list[Turn]) -> None:
    orphan = await _spawn(None)
    async with SessionLocal() as session:
        assert not await status_svc.may_drive(session, orphan)


async def test_only_a_conversation_mid_turn_may_be_named_parent(
    turns: list[Turn], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(svc, "is_working", common.is_working)
    parent_id, parent = await _parent_chat()
    with pytest.raises(SubSessionError, match="not running a turn"):
        await _spawn(parent)
    monkeypatch.setattr(events, "_live_streams", {("chat", parent_id): 1})
    assert await _spawn(parent)


async def test_a_topic_spawned_by_a_topic_nests_under_it(turns: list[Turn]) -> None:
    async with SessionLocal() as session:
        topic = Topic(title="Lead topic", slug=f"lead-{datetime.now(UTC).timestamp()}")
        session.add(topic)
        await session.commit()
        lead_id, lead = topic.id, topic.public_id
    child = await _spawn(lead, kind="topic")
    beside = await _spawn((await _parent_chat())[1], kind="topic")
    async with SessionLocal() as session:
        nested = await load(session, child)
        loose = await load(session, beside)
    assert nested is not None and isinstance(nested.row, Topic)
    assert nested.row.parent_id == lead_id
    assert loose is not None and isinstance(loose.row, Topic) and loose.row.parent_id is None


async def test_concurrent_spawns_respect_the_running_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _limit("sub_sessions_max_running", 2)
    release = _hold_turns(monkeypatch)
    children = await asyncio.gather(*(_spawn(None, f"job {i}") for i in range(5)))
    states = [(await _row(c)).state for c in children]
    assert states.count("started") == 2 and states.count("queued") == 3
    release.set()
    await _drain()


async def test_send_outside_a_tree_is_refused_at_the_running_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _limit("sub_sessions_max_running", 1)
    release = _hold_turns(monkeypatch)
    await _spawn(None, "busy")
    _other_id, other = await _parent_chat("Somebody's chat")
    async with SessionLocal() as session:
        with pytest.raises(SubSessionError, match="sub_sessions_max_running"):
            await svc.send(session, other, "hello")
    release.set()
    await _drain()


async def test_a_wait_that_saw_the_child_finish_can_still_arm_the_handback(
    turns: list[Turn],
) -> None:
    _parent_id, parent = await _parent_chat()
    child = await _spawn(parent, notify_parent=False)
    await _drain()
    assert (await _row(child)).handback_status == "skipped"
    async with SessionLocal() as session:
        await svc.arm_notify(session, child)
    assert (await _row(child)).handback_status == "pending"


async def test_cancelling_an_agent_child_frees_its_slot_at_once(
    turns: list[Turn], monkeypatch: pytest.MonkeyPatch
) -> None:
    stopped: list[str] = []

    async def stop(conv: Any) -> None:
        stopped.append(conv.public_id)

    monkeypatch.setattr(runner, "stop", stop)
    _parent_id, parent = await _parent_chat()
    _agent_id, agent_public = await _agent_child(parent, task_prompt="x", status="running")
    async with SessionLocal() as session:
        await svc.cancel(session, parent)
        assert await svc.running_count(session) == 0
    assert stopped == [parent, agent_public]
    assert (await _row(agent_public)).outcome == "cancelled"


async def test_an_agent_parent_gets_one_notice_until_its_run_rests(
    turns: list[Turn], monkeypatch: pytest.MonkeyPatch
) -> None:
    from tests.test_agents import _make_agent

    sent: list[str] = []

    def start_turn(conv: Any, prompt: str, **_kw: Any) -> None:
        common.mark_dispatched(conv.public_id)  # as the real runner does for an agent
        sent.append(prompt)

    monkeypatch.setattr(runner, "start_turn", start_turn)
    monkeypatch.setattr(common, "_AGENT_DISPATCH", {})

    class Ready:
        ready = True

    monkeypatch.setattr(
        "precursor.backend.services.agents.manager.get_agent_manager", lambda: Ready()
    )
    agent_id = await _make_agent(task_prompt="lead", status="idle")
    async with SessionLocal() as session:
        agent = await session.get(AgentSession, agent_id)
        assert agent is not None
        lead = agent.public_id
        for name in ("a", "b"):
            _cid, child = await _parent_chat(name)
            session.add(
                SubSession(
                    child_public_id=child,
                    child_kind="chat",
                    parent_public_id=lead,
                    parent_kind="agent",
                    root_public_id=lead,
                    state="started",
                    notify_parent=True,
                )
            )
        await session.commit()
        rows = (await session.execute(select(SubSession))).scalars().all()
        children = [r.child_public_id for r in rows]

    await handback.child_rested(children[0], "idle")
    await handback.child_rested(children[1], "idle")
    assert len(sent) == 1  # the second waits: the agent has not picked up the first yet
    assert (await _row(children[1])).handback_status == "pending"


async def test_shutdown_reports_nothing_and_starts_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    never = asyncio.Event()
    started: list[str | None] = []

    async def blocking(_kind: str, _id: int, prompt: str, **kw: Any) -> TurnResult:
        started.append(kw.get("message_kind"))
        await never.wait()
        return TurnResult()

    monkeypatch.setattr("precursor.backend.services.turn.run_container_turn", blocking)
    _parent_id, parent = await _parent_chat()
    child = await _spawn(parent)
    await asyncio.sleep(0)
    await runner.shutdown()
    assert started == [None]
    row = await _row(child)
    assert (row.state, row.handback_status) == ("started", None)
    # Still stopping after the ticker: a turn ending meanwhile reports nothing.
    await handback.child_rested(child, "idle")
    assert (await _row(child)).state == "started"


async def test_an_interrupted_agent_child_is_settled_as_failed() -> None:
    _parent_id, parent = await _parent_chat()
    _agent_id, agent = await _agent_child(parent, task_prompt="x", status="interrupted")
    async with SessionLocal() as session:
        row = (
            await session.execute(select(SubSession).where(SubSession.child_public_id == agent))
        ).scalar_one()
        row.updated_at = datetime.now(UTC) - timedelta(minutes=5)
        await session.commit()
    assert await queue.settle_orphans() == [(agent, "failed")]


async def test_cancelling_a_parked_child_frees_its_slot(turns: list[Turn]) -> None:
    _parent_id, parent = await _parent_chat()
    child_id, child = await _parent_chat("Parked")
    async with SessionLocal() as session:
        session.add(_link(child, parent, outcome=queue.PARKED))
        session.add(ToolApproval(chat_id=child_id, tool_call_id="c1", tool_name="x__y"))
        await session.commit()
        await svc.cancel(session, child)
        assert await svc.running_count(session) == 0
    assert (await _row(child)).outcome == "cancelled"


async def test_a_parent_parked_on_an_approval_waits_for_its_notices(turns: list[Turn]) -> None:
    parent_id, parent = await _parent_chat()
    # Parked before the spawn: the child's turn may finish before the next await.
    async with SessionLocal() as session:
        session.add(ToolApproval(chat_id=parent_id, tool_call_id="p1", tool_name="x__y"))
        await session.commit()
    child = await _spawn(parent)
    await _drain()
    assert (await _row(child)).handback_status == "pending"
    assert [t[3] for t in turns] == [None]


def test_a_title_defaults_to_the_opening_words_of_the_brief() -> None:
    assert svc._title("  Research  ", "x") == "Research"
    assert svc._title(None, "Find the bug") == "Find the bug"
    long = "Please propose exactly three alternative headlines for this draft release note now"
    derived = svc._title(None, long)
    assert derived.endswith("…") and len(derived) <= 61
    assert derived.startswith("Please propose exactly three alternative headlines")


async def test_an_answered_approval_not_yet_run_keeps_the_child_parked() -> None:
    _parent_id, parent = await _parent_chat()
    child_id, child = await _parent_chat("Parked")
    async with SessionLocal() as session:
        session.add(
            _link(
                child,
                parent,
                outcome=queue.PARKED,
                updated_at=datetime.now(UTC) - timedelta(minutes=5),
            )
        )
        session.add(
            ToolApproval(
                chat_id=child_id,
                tool_call_id="c1",
                tool_name="x__y",
                status="approved",
                decided_at=datetime.now(UTC) - timedelta(minutes=5),
            )
        )
        await session.commit()
    # Answered, but the browser never asked to resume: not finished.
    assert await queue.settle_orphans() == []


async def test_restarting_a_finished_child_respects_the_children_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _limit("sub_sessions_max_children", 1)
    release = asyncio.Event()
    calls = 0

    async def turn(*_a: Any, **_kw: Any) -> TurnResult:
        nonlocal calls
        calls += 1
        if calls > 1:
            await release.wait()
        return TurnResult()

    monkeypatch.setattr("precursor.backend.services.turn.run_container_turn", turn)
    _parent_id, parent = await _parent_chat()
    first = await _spawn(parent, notify_parent=False)
    await _drain()
    await _spawn(parent, notify_parent=False)
    async with SessionLocal() as session:
        with pytest.raises(SubSessionError, match="sub_sessions_max_children"):
            await svc.send(session, first, "again")
    release.set()


async def test_cancel_drops_reports_not_yet_delivered(
    turns: list[Turn], monkeypatch: pytest.MonkeyPatch
) -> None:
    parent, child = await _report_pending_on_busy_parent(monkeypatch)
    async with SessionLocal() as session:
        await svc.cancel(session, parent)
    assert (await _row(child)).handback_status == "skipped"


async def test_a_queued_child_the_user_is_talking_to_waits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _limit("sub_sessions_max_running", 1)
    release = _hold_turns(monkeypatch)
    await _spawn(None, "first")
    second = await _spawn(None, "second")
    async with SessionLocal() as session:
        conv = await load(session, second)
        assert conv is not None
    monkeypatch.setattr(events, "_live_streams", {("chat", conv.id): 1})
    release.set()
    await _drain()
    assert (await _row(second)).state == "queued"

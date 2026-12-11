"""Reports to an agent parent survive a restart (#587).

The notice is stored as the agent's pending turn, with its text, in the commit
that acknowledges the reports; it is owed until the agent's run takes it.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, select, update

from precursor.backend.db import SessionLocal
from precursor.backend.models import (
    AgentRun,
    AgentSession,
    PendingTurn,
    SubSession,
    ToolApproval,
)
from precursor.backend.services.sub_session_ticker import SubSessionTicker
from precursor.backend.services.sub_sessions import common, delivery, handback, queue, runner
from precursor.backend.services.sub_sessions import spawn as svc
from tests.sub_session_helpers import (  # noqa: F401 (fixtures)
    _agent_child,
    _agent_parent,
    _clean,
    _parent_chat,
    _parents_are_mid_turn,
    _row,
)

Sent = tuple[str, str | None]


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[Sent]:
    """Notices sent to the agent, with their stored notice; dispatched as the
    real runner does, but not handed to the agent (a stop before it took them)."""
    monkeypatch.setattr(delivery, "_SENDING", set())
    prompts: list[Sent] = []

    def start_turn(conv: Any, prompt: str, **kw: Any) -> bool:
        common.mark_dispatched(conv.public_id)
        prompts.append((prompt, kw.get("notice_id")))
        return True

    monkeypatch.setattr(runner, "start_turn", start_turn)
    return prompts


async def _report(monkeypatch: pytest.MonkeyPatch) -> tuple[int, str, str]:
    """A child of an idle agent finished and its report was sent to the agent."""
    agent_id, lead, [child] = await _agent_parent(monkeypatch, "Research")
    await handback.child_rested(child, "idle")
    return agent_id, lead, child


async def _owed(agent_id: int) -> list[PendingTurn]:
    async with SessionLocal() as session:
        found = await session.execute(
            select(PendingTurn).where(
                PendingTurn.kind == "agent", PendingTurn.container_id == agent_id
            )
        )
        return list(found.scalars())


def _restart(monkeypatch: pytest.MonkeyPatch) -> None:
    """The app stopped: what it was sending and dispatching is forgotten."""
    monkeypatch.setattr(common, "_AGENT_DISPATCH", {})
    monkeypatch.setattr(delivery, "_SENDING", set())


async def test_the_notice_is_stored_with_the_reports_acknowledged(
    sent: list[Sent], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent_id, _lead, child = await _report(monkeypatch)
    ((text, notice_id),) = sent
    assert "**Research**" in text
    assert (await _row(child)).handback_status == "delivered"
    (row,) = await _owed(agent_id)
    assert (row.prompt, row.message_public_id) == (text, notice_id)


async def test_the_notice_is_owed_no_more_once_sent() -> None:
    async with SessionLocal() as session:
        session.add(
            PendingTurn(
                kind="agent",
                container_id=1,
                user_message_id=0,
                message_public_id="n1",
                source=delivery.SOURCE,
                prompt="x",
            )
        )
        await session.commit()
    calls: list[str] = []

    async def send() -> None:
        calls.append("sent")

    await delivery.sent_to_agent(send(), "n1")
    assert calls == ["sent"] and await _owed(1) == []


async def test_a_notice_the_agent_never_got_is_sent_again_after_a_restart(
    sent: list[Sent], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent_id, _lead, _child = await _report(monkeypatch)
    _restart(monkeypatch)

    await SubSessionTicker().run_once()
    assert len(sent) == 2 and sent[1] == sent[0]
    assert len(await _owed(agent_id)) == 1


async def test_a_notice_this_process_is_still_sending_is_not_repeated(
    sent: list[Sent], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent_id, _lead, _child = await _report(monkeypatch)
    # The dispatch grace ran out before the message reached the agent's run.
    monkeypatch.setattr(common, "_AGENT_DISPATCH", {})

    await SubSessionTicker().run_once()
    assert len(sent) == 1
    assert len(await _owed(agent_id)) == 1


async def test_a_child_sent_again_before_the_agent_took_its_report_keeps_it_owed(
    sent: list[Sent], monkeypatch: pytest.MonkeyPatch
) -> None:
    _agent_id, _lead, child = await _report(monkeypatch)
    async with SessionLocal() as session:
        svc._rearm(await _row_in(session, child), notify=True)
        await session.commit()
    _restart(monkeypatch)

    await SubSessionTicker().run_once()
    assert len(sent) == 2 and "**Research**" in sent[1][0]


async def test_an_approval_notice_is_sent_again_as_it_was(
    sent: list[Sent], monkeypatch: pytest.MonkeyPatch
) -> None:
    _agent_id, _lead, [child] = await _agent_parent(monkeypatch, "Deploy")
    async with SessionLocal() as session:
        conv = await common.load(session, child)
        assert conv is not None
        session.add(ToolApproval(chat_id=conv.id, tool_call_id="c1", tool_name="x__y"))
        await session.commit()
    await SubSessionTicker().run_once()
    assert "approval" in sent[0][0]
    _restart(monkeypatch)

    await SubSessionTicker().run_once()
    assert sent[-1] == sent[0]
    assert (await _row(child)).state == "started"


async def test_a_busy_agent_gets_its_notice_once_at_rest(
    sent: list[Sent], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent_id, _lead, _child = await _report(monkeypatch)
    _restart(monkeypatch)
    await _set_status(agent_id, "running")
    await SubSessionTicker().run_once()
    assert len(sent) == 1

    await _set_status(agent_id, "idle")
    await SubSessionTicker().run_once()
    assert len(sent) == 2


async def test_a_deleted_agents_notice_is_dropped(
    sent: list[Sent], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent_id, _lead, _child = await _report(monkeypatch)
    _restart(monkeypatch)
    async with SessionLocal() as session:
        await session.execute(
            update(AgentSession).where(AgentSession.id == agent_id).values(current_run_id=None)
        )
        await session.execute(delete(AgentRun).where(AgentRun.agent_id == agent_id))
        await session.execute(delete(AgentSession).where(AgentSession.id == agent_id))
        await session.commit()

    await SubSessionTicker().run_once()
    assert len(sent) == 1
    assert await _owed(agent_id) == []


async def _row_in(session: Any, child: str) -> Any:
    found = await session.execute(select(SubSession).where(SubSession.child_public_id == child))
    return found.scalar_one()


async def _set_status(agent_id: int, status: str) -> None:
    async with SessionLocal() as session:
        await session.execute(
            update(AgentSession).where(AgentSession.id == agent_id).values(status=status)
        )
        await session.commit()


async def test_start_turn_settles_the_notice_once_the_agent_accepted_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(delivery, "_SENDING", set())
    monkeypatch.setattr(common, "_AGENT_DISPATCH", {})
    agent_id, lead, _children = await _agent_parent(monkeypatch)
    enqueued: list[Any] = []
    messages: list[tuple[int, str]] = []

    class Manager:
        ready = True

        def enqueue(self, coro: Any) -> None:
            enqueued.append(coro)

        async def send_message(self, target: int, text: str) -> None:
            messages.append((target, text))

    monkeypatch.setattr(
        "precursor.backend.services.agents.manager.get_agent_manager", lambda: Manager()
    )
    async with SessionLocal() as session:
        conv = await common.load(session, lead)
        assert conv is not None
        notice_id = await delivery.stage_agent_notice(session, conv, "report")
        await session.commit()
    assert runner.start_turn(conv, "report", notice_id=notice_id)
    assert len(await _owed(agent_id)) == 1
    (send,) = enqueued
    await send
    assert messages == [(agent_id, "report")]
    assert await _owed(agent_id) == [] and not delivery._SENDING


async def test_an_agent_owing_a_notice_is_not_settled_as_rested(
    sent: list[Sent], monkeypatch: pytest.MonkeyPatch
) -> None:
    _chat_id, grand = await _parent_chat()
    agent_id, agent = await _agent_child(grand, task_prompt="lead", status="idle")
    async with SessionLocal() as session:
        conv = await common.load(session, agent)
        assert conv is not None
        await delivery.stage_agent_notice(session, conv, "report")
        await session.execute(
            update(SubSession)
            .where(SubSession.child_public_id == agent)
            .values(updated_at=datetime.now(UTC) - timedelta(minutes=5))
        )
        await session.commit()
    _restart(monkeypatch)

    assert await queue.settle_orphans() == []
    assert len(await _owed(agent_id)) == 1

"""Reports to an agent parent survive a restart (#587): "sent" until its run takes them."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete, update

from precursor.backend.db import SessionLocal
from precursor.backend.models import AgentRun, AgentSession
from precursor.backend.services.sub_session_ticker import SubSessionTicker
from precursor.backend.services.sub_sessions import common, handback, runner
from tests.sub_session_helpers import (  # noqa: F401 (fixtures)
    _agent_parent,
    _clean,
    _parents_are_mid_turn,
    _row,
)
from tests.test_agents import _current_run_id


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Notices sent to the agent; dispatched as the real runner does."""
    prompts: list[str] = []

    def start_turn(conv: Any, prompt: str, **_kw: Any) -> bool:
        common.mark_dispatched(conv.public_id)
        prompts.append(prompt)
        return True

    monkeypatch.setattr(runner, "start_turn", start_turn)
    return prompts


async def _report(monkeypatch: pytest.MonkeyPatch) -> tuple[int, str, str]:
    """A child of an idle agent finished and its report was sent to the agent."""
    agent_id, lead, [child] = await _agent_parent(monkeypatch, "Research")
    await handback.child_rested(child, "idle")
    assert (await _row(child)).handback_status == "sent"
    return agent_id, lead, child


def _restart(monkeypatch: pytest.MonkeyPatch) -> None:
    """The app stopped: the in-memory dispatch is gone, and what was sent
    before was sent by another process."""
    monkeypatch.setattr(common, "_AGENT_DISPATCH", {})
    monkeypatch.setattr(handback, "_STARTED_AT", datetime.now(UTC) + timedelta(seconds=1))


async def _touch_run(agent_id: int) -> None:
    """The agent's run moved on (the message reached it)."""
    run_id = await _current_run_id(agent_id)
    async with SessionLocal() as session:
        await session.execute(update(AgentRun).where(AgentRun.id == run_id).values(status="idle"))
        await session.commit()


async def test_a_report_is_delivered_once_the_agents_run_rests(
    sent: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent_id, _lead, child = await _report(monkeypatch)
    assert len(sent) == 1 and "**Research**" in sent[0]

    run_id = await _current_run_id(agent_id)
    assert run_id is not None
    await handback.on_agent_run_rest(run_id)
    assert (await _row(child)).handback_status == "delivered"
    assert len(sent) == 1


async def test_a_report_the_agent_never_got_is_sent_again_after_a_restart(
    sent: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _agent_id, _lead, child = await _report(monkeypatch)
    _restart(monkeypatch)

    await SubSessionTicker().run_once()
    assert len(sent) == 2 and "**Research**" in sent[1]
    assert (await _row(child)).handback_status == "sent"


async def test_a_report_the_agent_took_is_settled_after_a_restart(
    sent: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent_id, _lead, child = await _report(monkeypatch)
    _restart(monkeypatch)
    await _touch_run(agent_id)

    await SubSessionTicker().run_once()
    assert len(sent) == 1
    assert (await _row(child)).handback_status == "delivered"


async def test_a_slow_send_of_this_process_is_not_repeated(
    sent: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    _agent_id, _lead, child = await _report(monkeypatch)
    # The dispatch grace ran out before the message reached the agent's run.
    monkeypatch.setattr(common, "_AGENT_DISPATCH", {})

    await SubSessionTicker().run_once()
    assert len(sent) == 1
    assert (await _row(child)).handback_status == "sent"


async def test_a_busy_agent_keeps_its_reports_sent(
    sent: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent_id, _lead, child = await _report(monkeypatch)
    _restart(monkeypatch)
    async with SessionLocal() as session:
        await session.execute(
            update(AgentSession).where(AgentSession.id == agent_id).values(status="running")
        )
        await session.commit()

    await SubSessionTicker().run_once()
    assert len(sent) == 1
    assert (await _row(child)).handback_status == "sent"


async def test_a_deleted_agents_sent_reports_are_skipped(
    sent: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    agent_id, _lead, child = await _report(monkeypatch)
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
    assert (await _row(child)).handback_status == "skipped"

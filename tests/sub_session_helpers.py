"""Fixtures and helpers shared by the sub-session tests (#575, #579).

Import the fixtures into a test module (``_clean`` and ``_parents_are_mid_turn``
are autouse there once imported; ``turns_fixture`` is requested as ``turns``).
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from typing import Any

import pytest
from sqlalchemy import delete, select

from precursor.backend.db import SessionLocal, init_db
from precursor.backend.models import (
    AgentSession,
    Chat,
    Message,
    MessageRole,
    PendingTurn,
    SubSession,
    SubSessionTree,
)
from precursor.backend.services import events
from precursor.backend.services.setting_rows import delete_setting, store_setting
from precursor.backend.services.sub_session_settings import LIMITS
from precursor.backend.services.sub_sessions import runner
from precursor.backend.services.sub_sessions import spawn as svc
from precursor.backend.services.turn import TurnResult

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
        await session.execute(delete(PendingTurn))
        await session.execute(delete(SubSessionTree))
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


@pytest.fixture(name="turns")
def turns_fixture(monkeypatch: pytest.MonkeyPatch) -> list[Turn]:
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
    """A link from a chat ``parent`` to ``child``, started unless ``state`` says otherwise."""
    return SubSession(
        child_public_id=child,
        child_kind=kind,
        parent_public_id=parent,
        parent_kind="chat",
        root_public_id=parent,
        **{"state": "started", **fields},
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


async def _agent_parent(monkeypatch: pytest.MonkeyPatch, *names: str) -> tuple[int, str, list[str]]:
    """An idle agent heading a started chat child per name, with a ready agent
    manager: the agent's id, its public id and its children's public ids."""
    from precursor.backend.services.sub_sessions import common
    from tests.test_agents import _make_agent

    monkeypatch.setattr(common, "_AGENT_DISPATCH", {})

    class Ready:
        ready = True

    monkeypatch.setattr(
        "precursor.backend.services.agents.manager.get_agent_manager", lambda: Ready()
    )
    agent_id = await _make_agent(task_prompt="lead", status="idle")
    children: list[str] = []
    async with SessionLocal() as session:
        agent = await session.get(AgentSession, agent_id)
        assert agent is not None
        lead = agent.public_id
        for name in names:
            _cid, child = await _parent_chat(name)
            children.append(child)
            link = _link(child, lead, notify_parent=True)
            link.parent_kind = "agent"
            session.add(link)
        await session.commit()
    return agent_id, lead, children

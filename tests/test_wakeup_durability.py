"""A topic's or chat's wakeup survives a restart (#587).

The wake message is stored with a pending turn in the commit that consumes the
wakeup; its turn runs from it and clears it. One a stop left is run again once,
unless something answered it.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import delete, select

from precursor.backend.db import SessionLocal, init_db
from precursor.backend.models import Message, MessageRole, PendingTurn
from precursor.backend.services import durable_turns, turn_lifecycle, wakeups
from precursor.backend.services.wakeup_ticker import SOURCE, WakeupTicker
from tests.test_wakeups import NOW, _make_due, _topic

Run = tuple[int, int | None]


@pytest.fixture(autouse=True)
async def _clean() -> AsyncIterator[None]:
    await init_db()
    async with SessionLocal() as session:
        await session.execute(delete(PendingTurn).where(PendingTurn.source == SOURCE))
        await session.commit()
    yield


@pytest.fixture(name="runs")
def runs_fixture(monkeypatch: pytest.MonkeyPatch) -> list[Run]:
    """Fake wake turns that answer; each recorded with the stored message it ran from."""
    seen: list[Run] = []

    async def fake_turn(_kind: str, topic_id: int, _prompt: str, **kw: Any) -> None:
        seen.append((topic_id, kw.get("user_message_id")))
        async with SessionLocal() as session:
            session.add(Message(topic_id=topic_id, role=MessageRole.ASSISTANT, content="awake"))
            await session.commit()

    monkeypatch.setattr("precursor.backend.services.turn.run_container_turn", fake_turn)
    return seen


async def _due_topic() -> int:
    topic_id = await _topic()
    async with SessionLocal() as session:
        await wakeups.schedule(
            session, "topic", topic_id, wake_at=NOW + timedelta(days=1), prompt="Check the build"
        )
    await _make_due("topic", topic_id)
    return topic_id


async def _owed(topic_id: int) -> list[int]:
    async with SessionLocal() as session:
        found = await session.execute(
            select(PendingTurn.user_message_id).where(
                PendingTurn.kind == "topic", PendingTurn.container_id == topic_id
            )
        )
        return list(found.scalars())


async def _wake_messages(topic_id: int) -> list[Message]:
    async with SessionLocal() as session:
        found = await session.execute(
            select(Message).where(
                Message.topic_id == topic_id, Message.kind == wakeups.MESSAGE_KIND_WAKEUP
            )
        )
        return list(found.scalars())


async def _settle(ticker: WakeupTicker) -> None:
    await asyncio.gather(*ticker._turns, return_exceptions=True)
    await asyncio.sleep(0)
    await asyncio.gather(*ticker._settling.values())


def _endless(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """Wake turns that run until stopped: the topics they started in."""
    started: list[int] = []

    async def endless(_kind: str, topic_id: int, *_a: Any, **_kw: Any) -> None:
        started.append(topic_id)
        await asyncio.Event().wait()

    monkeypatch.setattr("precursor.backend.services.turn.run_container_turn", endless)
    return started


async def test_the_wake_message_is_stored_with_the_wakeup_consumed(runs: list[Run]) -> None:
    topic_id = await _due_topic()
    ticker = WakeupTicker()
    await ticker.run_once()
    (message,) = await _wake_messages(topic_id)
    assert message.role == MessageRole.USER and "Check the build" in message.content
    await _settle(ticker)
    # The turn ran from the stored message, then owed nothing more.
    assert runs == [(topic_id, message.id)]
    assert await _owed(topic_id) == []


async def test_a_wake_turn_cut_by_a_shutdown_runs_again_once(
    runs: list[Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    topic_id = await _due_topic()
    with monkeypatch.context() as patch:
        started = asyncio.Event()

        async def endless(*_a: Any, **_kw: Any) -> None:
            started.set()
            await asyncio.Event().wait()

        patch.setattr("precursor.backend.services.turn.run_container_turn", endless)
        ticker = WakeupTicker()
        await ticker.run_once()
        await asyncio.wait_for(started.wait(), 5)
        await ticker.stop()
    (message,) = await _wake_messages(topic_id)
    assert await _owed(topic_id) == [message.id]
    after = WakeupTicker()
    await after.run_once()
    await _settle(after)
    assert runs == [(topic_id, message.id)]
    # Run once: a later tick starts nothing.
    await after.run_once()
    await _settle(after)
    assert len(runs) == 1
    assert await _owed(topic_id) == []


async def test_a_wake_turn_answered_before_the_stop_is_only_dropped(runs: list[Run]) -> None:
    topic_id = await _topic()
    async with SessionLocal() as session:
        await durable_turns.stage(
            session, "topic", topic_id, "wake", message_kind="wakeup", source=SOURCE
        )
        session.add(Message(topic_id=topic_id, role=MessageRole.ASSISTANT, content="done"))
        await session.commit()
    ticker = WakeupTicker()
    await ticker.run_once()
    await _settle(ticker)
    assert runs == []
    assert await _owed(topic_id) == []


async def test_a_wake_turn_owed_waits_while_the_conversation_is_busy(runs: list[Run]) -> None:
    topic_id = await _topic()
    async with SessionLocal() as session:
        await durable_turns.stage(
            session, "topic", topic_id, "wake", message_kind="wakeup", source=SOURCE
        )
        await session.commit()
    ticker = WakeupTicker()
    with turn_lifecycle.reserved("topic", topic_id):
        await ticker.run_once()
    assert runs == []
    await ticker.run_once()
    await _settle(ticker)
    assert len(runs) == 1


async def test_stopping_a_wake_turn_owes_it_no_more(monkeypatch: pytest.MonkeyPatch) -> None:
    topic_id = await _due_topic()
    started = asyncio.Event()

    async def endless(*_a: Any, **_kw: Any) -> None:
        started.set()
        await asyncio.Event().wait()

    monkeypatch.setattr("precursor.backend.services.turn.run_container_turn", endless)
    ticker = WakeupTicker()
    await ticker.run_once()
    await asyncio.wait_for(started.wait(), 5)
    assert len(await _owed(topic_id)) == 1
    await turn_lifecycle.cancel_running_turns("topic", topic_id)
    await _settle(ticker)
    assert await _owed(topic_id) == []


async def test_a_wake_turn_cut_mid_reply_is_dropped(runs: list[Run]) -> None:
    topic_id = await _topic()
    async with SessionLocal() as session:
        await durable_turns.stage(
            session, "topic", topic_id, "wake", message_kind="wakeup", source=SOURCE
        )
        # A tool round stored before the stop: the reply had started.
        session.add(
            Message(topic_id=topic_id, role=MessageRole.ASSISTANT, content="", tool_calls="[]")
        )
        await session.commit()
    ticker = WakeupTicker()
    await ticker.run_once()
    await _settle(ticker)
    assert runs == []
    assert await _owed(topic_id) == []


async def test_a_chat_parked_on_an_approval_is_moved_on_from_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from precursor.backend.models import Chat, ToolApproval
    from precursor.backend.services import events

    published: list[str] = []

    async def spy(**kw: Any) -> None:
        published.append(f"approval:{kw.get('chat_id')}")

    monkeypatch.setattr(events, "publish_approval_changed", spy)
    async with SessionLocal() as session:
        chat = Chat(title="Parked", slug=f"parked-{asyncio.get_running_loop().time()}")
        session.add(chat)
        await session.flush()
        session.add(ToolApproval(chat_id=chat.id, tool_call_id="c1", tool_name="x__y"))
        await session.commit()
        row = await durable_turns.stage(
            session, "chat", chat.id, "wake", message_kind="wakeup", source=SOURCE
        )
        await session.commit()
        chat_id = chat.id
    await durable_turns.announce("chat", chat_id)
    async with SessionLocal() as session:
        found = await session.execute(
            select(Message.id, Message.role).where(Message.chat_id == chat_id).order_by(Message.id)
        )
        rows = list(found.all())
    # The "not run" tool row lands before the wake message.
    assert [r.role for r in rows] == [MessageRole.TOOL, MessageRole.USER]
    assert rows[-1].id == row.user_message_id
    assert published == [f"approval:{chat_id}"]


async def test_a_wake_turn_stopped_before_it_starts_owes_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topic_id = await _due_topic()
    started = _endless(monkeypatch)
    ticker = WakeupTicker()
    await ticker.run_once()
    # Stopped before the task ran a step: its turn never began.
    assert await turn_lifecycle.cancel_running_turns("topic", topic_id)
    await _settle(ticker)
    assert started == []
    assert await _owed(topic_id) == []
    await ticker.run_once()
    await asyncio.sleep(0)
    assert started == []


async def test_recovery_does_not_restart_a_wake_turn_stopped_meanwhile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first = await _topic()
    async with SessionLocal() as session:
        await durable_turns.stage(
            session, "topic", first, "wake", message_kind="wakeup", source=SOURCE
        )
        await session.commit()
    second = await _due_topic()
    started = _endless(monkeypatch)
    ticker = WakeupTicker()
    with turn_lifecycle.reserved("topic", first):
        await ticker.run_once()  # wakes the second; the first is busy
    await asyncio.sleep(0)
    assert started == [second]

    checking, resume = asyncio.Event(), asyncio.Event()
    real_outcome = durable_turns.outcome

    async def slow_outcome(session: Any, row: PendingTurn) -> Any:
        if row.container_id == first:
            checking.set()
            await resume.wait()
        return await real_outcome(session, row)

    monkeypatch.setattr(durable_turns, "outcome", slow_outcome)
    tick = asyncio.create_task(ticker.run_once())
    await asyncio.wait_for(checking.wait(), 5)
    # The user stops the second while the tick checks the first.
    assert await turn_lifecycle.cancel_running_turns("topic", second)
    resume.set()
    await tick
    await asyncio.sleep(0)
    assert started == [second, first]
    assert await turn_lifecycle.cancel_running_turns("topic", first)
    await _settle(ticker)
    assert await _owed(second) == []


async def test_a_wake_turn_stopped_just_before_shutdown_stays_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topic_id = await _due_topic()
    started = _endless(monkeypatch)
    ticker = WakeupTicker()
    await ticker.run_once()
    await asyncio.sleep(0)
    assert started == [topic_id]
    (task,) = ticker._turns
    task.cancel()  # the user's Stop
    await asyncio.sleep(0)
    # The task ended; its done callbacks are still queued when shutdown begins.
    assert task.done() and not ticker._settling
    await ticker.stop()
    assert await _owed(topic_id) == []

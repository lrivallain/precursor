"""One turn at a time per conversation (#579): ``turn_lifecycle.reserved``.

A starter reserves the conversation before its first await; the turn it then
tracks keeps the reservation until it ends. Any other starter meanwhile is
refused: the stream routes answer 409, the wakeup ticker waits.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from precursor.backend.db import SessionLocal
from precursor.backend.main import create_app
from precursor.backend.models import Message, Topic
from precursor.backend.services import turn_lifecycle, wakeups
from precursor.backend.services.wakeup_ticker import WakeupTicker
from tests.test_wakeups import _no_owed_wakeups  # noqa: F401 (autouse fixture)

KEY = ("chat", 8101)


async def _settled(task: asyncio.Task[Any]) -> None:
    """Wait for ``task`` and for its done callbacks (they run one loop step later)."""
    await task
    await asyncio.sleep(0)


async def test_a_reservation_refuses_a_second_starter_until_released() -> None:
    assert not turn_lifecycle.is_busy(*KEY)
    with turn_lifecycle.reserved("chat", 8101):
        assert turn_lifecycle.is_busy(*KEY)
        assert turn_lifecycle.holds(*KEY)
        with pytest.raises(turn_lifecycle.TurnBusy), turn_lifecycle.reserved("chat", 8101):
            pass
    assert not turn_lifecycle.is_busy(*KEY)
    assert not turn_lifecycle.holds(*KEY)


async def test_the_turn_tracked_inside_takes_the_reservation_over() -> None:
    release = asyncio.Event()
    with turn_lifecycle.reserved("chat", 8101) as reservation:
        task = asyncio.create_task(release.wait())
        turn_lifecycle.track("chat", 8101, task)
        assert reservation.bound
    # The block is over, the turn is not: the conversation stays held.
    assert turn_lifecycle.is_busy(*KEY)
    release.set()
    await _settled(task)
    assert not turn_lifecycle.is_busy(*KEY)


async def test_a_turn_started_elsewhere_never_takes_a_reservation_over() -> None:
    go, release = asyncio.Event(), asyncio.Event()

    async def other_starter() -> None:
        await go.wait()
        turn = asyncio.create_task(release.wait())
        turn_lifecycle.track("chat", 8101, turn)
        await turn

    # Created before the reservation, so it doesn't share the reserving context.
    other = asyncio.create_task(other_starter())
    with turn_lifecycle.reserved("chat", 8101) as reservation:
        go.set()
        await asyncio.sleep(0.01)
        assert not reservation.bound
    release.set()
    await _settled(other)


async def test_the_stream_starts_its_turn_before_the_relay_is_read() -> None:
    ran = asyncio.Event()

    async def inner() -> AsyncIterator[dict[str, str]]:
        ran.set()
        yield {"event": "delta", "data": "a"}

    with turn_lifecycle.reserved("chat", 8101) as reservation:
        stream = turn_lifecycle.lifecycle_stream("chat", 8101, inner())
        assert reservation.bound
    await asyncio.wait_for(ran.wait(), 5)
    events = [evt async for evt in stream]
    assert [e["event"] for e in events] == ["turn", "delta"]


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        yield c


def _create(client: TestClient, kind: str) -> int:
    r = client.post("/api/topics" if kind == "topic" else "/api/chats", json={"title": "Busy"})
    assert r.status_code in (200, 201), r.text
    return int(r.json()["id"])


async def _user_messages(kind: str, cid: int) -> int:
    column = Message.topic_id if kind == "topic" else Message.chat_id
    async with SessionLocal() as session:
        found = await session.execute(select(func.count(Message.id)).where(column == cid))
        return int(found.scalar_one())


@pytest.mark.parametrize("kind", ["topic", "chat"])
async def test_a_send_while_another_turn_holds_the_conversation_is_refused(
    client: TestClient, kind: turn_lifecycle.ContainerKind
) -> None:
    cid = _create(client, kind)
    base = f"/api/{'topics' if kind == 'topic' else 'chats'}/{cid}"
    with turn_lifecycle.reserved(kind, cid):
        sent = client.post(f"{base}/messages/stream", json={"content": "hello"})
        resumed = client.post(f"{base}/approvals/resume")
    assert sent.status_code == 409
    assert "already running" in sent.json()["detail"]
    assert resumed.status_code == 409
    # Refused before anything was stored: the prompt goes back to the composer.
    assert await _user_messages(kind, cid) == 0


async def test_a_wakeup_waits_while_another_turn_holds_the_conversation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with SessionLocal() as session:
        topic = Topic(title="Twice", slug=f"twice-{datetime.now(UTC).timestamp()}")
        session.add(topic)
        await session.commit()
        topic_id = topic.id
    started: list[int] = []
    release = asyncio.Event()

    async def fake_turn(_kind: str, container_id: int, _prompt: str, **_kw: Any) -> None:
        started.append(container_id)
        await release.wait()

    monkeypatch.setattr("precursor.backend.services.turn.run_container_turn", fake_turn)
    due = datetime.now(UTC) - timedelta(seconds=1)
    first = wakeups.Wakeup(topic_id=topic_id, wake_at=due, prompt="one")
    ticker = WakeupTicker()
    async with SessionLocal() as session:
        session.add(first)
        await session.commit()
    with turn_lifecycle.reserved("topic", topic_id):
        # A user turn holds it: the wakeup waits.
        await ticker.run_once()
    assert started == []
    await ticker.run_once()
    await asyncio.sleep(0)
    assert started == [topic_id]
    # Due again while that turn runs: it waits instead of starting a second one.
    async with SessionLocal() as session:
        session.add(wakeups.Wakeup(topic_id=topic_id, wake_at=due, prompt="two"))
        await session.commit()
    await ticker.run_once()
    assert started == [topic_id]
    release.set()
    for task in list(ticker._turns):
        await task

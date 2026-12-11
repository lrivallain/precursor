"""A scheduled run waiting for its busy topic holds no scheduler worker (#608)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import select

from precursor.backend.config import get_settings
from precursor.backend.db import SessionLocal
from precursor.backend.models import TopicSchedule
from precursor.backend.services import scheduler as scheduler_mod
from tests.test_turn_starters import _gated_turns, _held_elsewhere, _topic


async def _scheduled(title: str) -> int:
    topic_id = await _topic()
    async with SessionLocal() as session:
        session.add(
            TopicSchedule(topic_id=topic_id, prompt=title, interval_seconds=3600, status="running")
        )
        await session.commit()
    return topic_id


async def _schedule(topic_id: int) -> TopicSchedule:
    async with SessionLocal() as session:
        found = await session.execute(
            select(TopicSchedule).where(TopicSchedule.topic_id == topic_id)
        )
        return found.scalar_one()


@pytest.fixture
async def one_worker(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[scheduler_mod.Scheduler]:
    """A scheduler with one worker and no ticker, fed by hand."""
    settings = get_settings().model_copy(update={"scheduler_concurrency": 1})
    sched = scheduler_mod.Scheduler(settings)
    sched._running = True
    sched._tasks.append(asyncio.create_task(sched._worker()))
    yield sched
    await sched.stop()


def _run_timeout(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    async def timeout(_session: Any) -> float:
        return seconds

    monkeypatch.setattr(scheduler_mod, "resolve_scheduled_run_timeout_seconds", timeout)


async def _until(check: Any) -> None:
    async with asyncio.timeout(10):
        while not check():
            await asyncio.sleep(0.02)


async def test_a_run_waiting_for_its_topic_frees_the_worker(
    monkeypatch: pytest.MonkeyPatch, one_worker: scheduler_mod.Scheduler
) -> None:
    ran, release = _gated_turns(monkeypatch)
    release.set()
    _run_timeout(monkeypatch, 30)
    busy, free = await _scheduled("Busy"), await _scheduled("Free")
    async with _held_elsewhere(busy):
        for topic_id in (busy, free):
            one_worker._inflight.add(("topic", topic_id))
            await one_worker._queue.put(("topic", topic_id))
        # The only worker went on to the free topic while the busy one waits.
        await _until(lambda: ran == [free])
        assert ("topic", busy) in one_worker._inflight
        assert (await _schedule(busy)).status == "running"
    # Free again: the waiting run comes back to the queue and runs.
    await _until(lambda: ran == [free, busy])
    await _until(lambda: ("topic", busy) not in one_worker._inflight)
    assert (await _schedule(busy)).status == "ok"


async def test_a_run_busy_for_its_whole_wait_is_skipped(
    monkeypatch: pytest.MonkeyPatch, one_worker: scheduler_mod.Scheduler
) -> None:
    ran, _release = _gated_turns(monkeypatch)
    _run_timeout(monkeypatch, 0.3)
    busy = await _scheduled("Busy")
    async with _held_elsewhere(busy):
        one_worker._inflight.add(("topic", busy))
        await one_worker._queue.put(("topic", busy))
        await _until(lambda: ("topic", busy) not in one_worker._inflight)
    schedule = await _schedule(busy)
    assert schedule.status == "skipped"
    assert "0.3s" in (schedule.last_error or "")
    assert ran == []
    assert busy not in one_worker._wait_until


async def test_stopping_the_scheduler_ends_its_waiting_runs(
    monkeypatch: pytest.MonkeyPatch, one_worker: scheduler_mod.Scheduler
) -> None:
    _gated_turns(monkeypatch)
    _run_timeout(monkeypatch, 30)
    busy = await _scheduled("Busy")
    async with _held_elsewhere(busy):
        await one_worker._queue.put(("topic", busy))
        await _until(lambda: bool(one_worker._waiters))
        waiters = set(one_worker._waiters)
        await asyncio.wait_for(one_worker.stop(), 5)
    assert all(w.done() for w in waiters)


async def test_a_run_turned_off_while_it_waits_is_released(
    monkeypatch: pytest.MonkeyPatch, one_worker: scheduler_mod.Scheduler
) -> None:
    from sqlalchemy import update

    ran, release = _gated_turns(monkeypatch)
    release.set()
    _run_timeout(monkeypatch, 30)
    busy = await _scheduled("Busy")
    async with _held_elsewhere(busy):
        one_worker._inflight.add(("topic", busy))
        await one_worker._queue.put(("topic", busy))
        await _until(lambda: bool(one_worker._waiters))
        async with SessionLocal() as session:  # the user turns the schedule off
            await session.execute(
                update(TopicSchedule).where(TopicSchedule.topic_id == busy).values(enabled=False)
            )
            await session.commit()
    await _until(lambda: ("topic", busy) not in one_worker._inflight)
    # Not left "running" (which no tick or Run now would ever pick up again).
    assert (await _schedule(busy)).status == "idle"
    assert busy not in one_worker._wait_until
    assert ran == []


async def test_a_run_whose_wait_ran_out_stays_skipped_once_its_topic_frees(
    monkeypatch: pytest.MonkeyPatch, one_worker: scheduler_mod.Scheduler
) -> None:
    ran, release = _gated_turns(monkeypatch)
    _run_timeout(monkeypatch, 30)  # the other run holds the worker until released
    busy, other = await _scheduled("Busy"), await _scheduled("Other")
    # Only the busy run's wait is short.
    one_worker._wait_until[busy] = asyncio.get_running_loop().time() + 0.3
    async with _held_elsewhere(busy):
        for topic_id in (busy, other):
            one_worker._inflight.add(("topic", topic_id))
            await one_worker._queue.put(("topic", topic_id))
        # The worker is held by the other run while the busy one's wait runs out.
        await _until(lambda: ran == [other])
        await _until(lambda: busy in one_worker._expired and one_worker._queue.qsize() == 1)
    release.set()  # the topic is free by the time the worker dequeues it again
    await _until(lambda: ("topic", busy) not in one_worker._inflight)
    schedule = await _schedule(busy)
    assert schedule.status == "skipped"
    assert ran == [other]
    assert busy not in one_worker._expired
    assert busy not in one_worker._wait_until

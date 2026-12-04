"""LoopLock: a process-wide lock that survives the tests' many event loops (#564)."""

from __future__ import annotations

import asyncio
import gc
import weakref

from precursor.backend.services.agents.manager import AgentManager
from precursor.backend.services.loop_lock import LoopLock


async def _contend(lock: LoopLock) -> list[str]:
    """Make a second caller wait on the lock, which binds an ``asyncio.Lock`` to the loop."""
    order: list[str] = []

    async def second() -> None:
        async with lock:
            order.append("second")

    async with lock:
        waiter = asyncio.create_task(second())
        await asyncio.sleep(0)
        order.append("first")
    await waiter
    return order


def test_a_lock_contended_in_one_loop_still_works_in_the_next() -> None:
    lock = LoopLock()
    assert asyncio.run(_contend(lock)) == ["first", "second"]
    # A plain asyncio.Lock raises "bound to a different event loop" here.
    assert asyncio.run(_contend(lock)) == ["first", "second"]


def test_a_closed_loop_is_not_kept_alive_by_its_lock() -> None:
    lock = LoopLock()
    loops: list[weakref.ref[asyncio.AbstractEventLoop]] = []

    async def contend_and_note_loop() -> None:
        loops.append(weakref.ref(asyncio.get_running_loop()))
        await _contend(lock)

    asyncio.run(contend_and_note_loop())
    # The next loop's first use drops the closed one's lock.
    asyncio.run(contend_and_note_loop())
    gc.collect()
    assert loops[0]() is None
    assert len(lock._locks) == 1


def test_agent_manager_lifecycle_lock_is_per_loop() -> None:
    # The flaky failure: the manager is a process-wide singleton, so its
    # lifecycle lock outlives each TestClient's event loop.
    manager = AgentManager()
    asyncio.run(_contend(manager._lock))
    asyncio.run(_contend(manager._lock))
    asyncio.run(_contend(manager._events_lock))
    asyncio.run(_contend(manager._events_lock))

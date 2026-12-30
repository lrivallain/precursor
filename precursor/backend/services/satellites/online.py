"""What a satellite coming back sets off (ADR-0003, issue #703, v3b).

Conversations and workflow steps that wait for a satellite go on as soon as it
connects, rather than at their next tick. Each reaction runs on its own and
failing one doesn't stop the other; the tickers (``WakeupTicker``, the
scheduler's workflow sweep) catch up with anything missed here, after a
restart too.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable

logger = logging.getLogger(__name__)

_pending: set[asyncio.Task[None]] = set()


def on_back(name: str) -> None:
    """Start the reactions to satellite ``name`` connecting, in the background."""
    task = asyncio.create_task(_react(name), name=f"satellite-back-{name}")
    _pending.add(task)
    task.add_done_callback(_pending.discard)


async def _react(name: str) -> None:
    await _guarded(name, "wakeups", _wakeups())
    await _guarded(name, "workflow steps", _steps(name))


async def _guarded(name: str, what: str, work: Awaitable[None]) -> None:
    try:
        await work
    except Exception:
        logger.warning(
            "Satellite %s is back, but its waiting %s failed.", name, what, exc_info=True
        )


async def _wakeups() -> None:
    from precursor.backend.services.wakeup_ticker import get_wakeup_ticker

    # The ticker makes due what waits for a connected satellite, then wakes it.
    await get_wakeup_ticker().nudge()


async def _steps(name: str) -> None:
    from precursor.backend.db import SessionLocal
    from precursor.backend.services.agents.manager import get_agent_manager
    from precursor.backend.services.agents.workflow_engine.satellite_wait import release_waiting

    manager = get_agent_manager()
    if not manager.ready:
        return  # a step can't start without the runtime: the scheduler's tick will
    async with SessionLocal() as session:
        await release_waiting(session, manager, name)

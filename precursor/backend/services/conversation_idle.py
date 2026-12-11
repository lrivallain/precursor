"""Whether a conversation is free for a headless turn, and waiting until it is.

Busy: a turn runs, streams or is reserved there (``turn_lifecycle.is_busy``),
or it waits on a tool approval (the user's answer resumes its own turn).
"""

from __future__ import annotations

import asyncio

from precursor.backend.db import SessionLocal
from precursor.backend.services import approvals, turn_lifecycle
from precursor.backend.services.events import get_bus


async def busy(
    kind: turn_lifecycle.ContainerKind, container_id: int, *, approvals_wait: bool = True
) -> bool:
    if turn_lifecycle.is_busy(kind, container_id):
        return True
    if not approvals_wait:
        return False
    async with SessionLocal() as session:
        waiting = await approvals.list_approvals(session, kind, container_id)
    return bool(waiting) or turn_lifecycle.is_busy(kind, container_id)


async def wait_until_free(
    kind: turn_lifecycle.ContainerKind, container_id: int, *, approvals_wait: bool = True
) -> None:
    """Return once the conversation is free. A reservation ends without an event:
    checked again every two seconds. ``approvals_wait=False`` waits for the running
    turn only, for a starter whose turn may take over open approvals."""
    async with get_bus().subscribe() as events:
        while await busy(kind, container_id, approvals_wait=approvals_wait):
            try:
                await asyncio.wait_for(events.get(), timeout=2)
            except TimeoutError:
                continue

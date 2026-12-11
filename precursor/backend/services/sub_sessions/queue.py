"""Start queued sub-sessions as run slots free up, and settle rows a restart orphaned."""

from __future__ import annotations

import contextlib
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.clock import utcnow
from precursor.backend.db import SessionLocal
from precursor.backend.models import SubSession
from precursor.backend.services import turn_lifecycle
from precursor.backend.services.events import publish_sub_session_changed
from precursor.backend.services.loop_lock import LoopLock
from precursor.backend.services.sub_session_settings import resolve_sub_session_limits
from precursor.backend.services.sub_sessions import budget, delivery, runner
from precursor.backend.services.sub_sessions.common import (
    Conversation,
    has_pending_approval,
    is_turn_running,
    is_working,
    last_decision_at,
    load,
)

# A started chat or topic child with no turn running for this long lost its turn
# (the app restarted mid-run): it is settled as failed so its parent hears of it.
_ORPHAN_GRACE = timedelta(seconds=60)
_RESUME_GRACE = timedelta(seconds=15)
_AGENT_RESTING = frozenset(
    {"idle", "completed", "waiting", "failed", "blocked", "cancelled", "interrupted"}
)

# An interrupted run (app restart, watchdog) never passes the completion seam.
_AGENT_OUTCOME = {
    "failed": "failed",
    "blocked": "blocked",
    "cancelled": "cancelled",
    "interrupted": "failed",
}

# Held around every check of the run limits and the start it allows (spawn,
# send, this queue), so concurrent callers can't all take the same free slot.
slot_lock = LoopLock()
# ``SubSession.outcome`` of a started chat or topic child whose turn parked on a
# tool approval: the user's answer resumes it outside the runner.
PARKED = "parked"


def _aware(moment: datetime) -> datetime:
    # SQLite hands timestamps back naive; they are stored UTC.
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


async def start_queued() -> int:
    """Start as many queued sub-sessions as there are free run slots; how many started."""
    from precursor.backend.services.sub_sessions.spawn import running_count

    started: list[tuple[Conversation, str, str | None]] = []
    async with slot_lock, SessionLocal() as session, contextlib.AsyncExitStack() as held:
        limits = await resolve_sub_session_limits(session)
        free = limits.max_running - await running_count(session)
        if free <= 0:
            return 0
        rows = await session.execute(
            select(SubSession)
            .where(SubSession.state == "queued")
            .order_by(SubSession.created_at, SubSession.id)
            .limit(free)
        )
        for row in rows.scalars():
            conv = await load(session, row.child_public_id)
            if conv is None:
                budget.tombstone(row)
                continue
            if not await _claim(session, conv, held):
                # The user opened it and started a turn there: wait for it.
                continue
            started.append((conv, row.prompt or "", row.parent_public_id))
            row.state, row.prompt = "started", None
        await session.commit()
        # Started before the lock is released, so a cancel can't slip between.
        for conv, prompt, _parent in started:
            runner.start_turn(conv, prompt)
    for parent in {p for _c, _p, p in started}:
        await publish_sub_session_changed(parent)
    return len(started)


async def _claim(
    session: AsyncSession, conv: Conversation, held: contextlib.AsyncExitStack
) -> bool:
    """Hold a queued child for its first turn; False while a turn of its own runs."""
    if conv.kind == "agent":
        return not await is_working(session, conv)
    if await has_pending_approval(session, conv):
        return False
    try:
        held.enter_context(turn_lifecycle.reserved(conv.kind, conv.id))
    except turn_lifecycle.TurnBusy:
        return False
    return True


async def settle_orphans() -> list[tuple[str, str]]:
    """Started children whose run is no longer going: ``(public_id, outcome)`` to report."""
    settled: list[tuple[str, str]] = []
    cutoff = utcnow() - _ORPHAN_GRACE
    async with SessionLocal() as session:
        rows = await session.execute(select(SubSession).where(SubSession.state == "started"))
        for row in rows.scalars():
            conv = await load(session, row.child_public_id)
            if conv is None:
                budget.tombstone(row)
                continue
            if (outcome := await _orphan_outcome(session, conv, row, cutoff)) is not None:
                settled.append((conv.public_id, outcome))
        await session.commit()
    return settled


async def _orphan_outcome(
    session: AsyncSession, conv: Conversation, row: SubSession, cutoff: datetime
) -> str | None:
    """How a started child's run ended, when nothing reported it; None while it works."""
    if conv.kind != "agent":
        if is_turn_running(conv.kind, conv.id) or await has_pending_approval(session, conv):
            return None
        if await delivery.in_flight(session, conv) is not None:
            # Its turn on its children's reports was cut short: the hand-back
            # runs it again (``delivery.recover``), and that turn reports.
            return None
        if row.outcome == PARKED:
            # The user answered the approval and the resumed turn has ended
            # (a short grace covers the gap before the resumed turn streams).
            decided = await last_decision_at(session, conv)
            if decided is not None and _aware(decided) >= utcnow() - _RESUME_GRACE:
                return None
            return "idle"
    if _aware(row.updated_at) >= cutoff:
        return None
    status = getattr(conv.row, "status", None)
    if conv.kind == "agent":
        return _AGENT_OUTCOME.get(status, "idle") if status in _AGENT_RESTING else None
    return "failed"

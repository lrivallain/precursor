"""Hand a sub-session's outcome back to its parent.

When a child rests (its turn ended, or its agent run reached a resting state),
its row records the outcome; a parent that asked to be told gets one marked
turn listing every child that finished since. A parent still busy keeps the
notices pending: the ticker delivers them once it rests, never as a second
concurrent turn. Rows are the source of truth, so a notice survives a restart
and is delivered once.
"""

from __future__ import annotations

import contextlib
import logging
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.clock import utcnow
from precursor.backend.db import SessionLocal
from precursor.backend.models import AgentRun, AgentSession, SubSession
from precursor.backend.services import durable_turns, turn_lifecycle
from precursor.backend.services.events import publish_sub_session_changed
from precursor.backend.services.retention_sweep import rowcount
from precursor.backend.services.sub_sessions import delivery, runner
from precursor.backend.services.sub_sessions.common import (
    MESSAGE_KIND_SUB_SESSION,
    Conversation,
    clear_dispatch,
    dispatch_pending,
    has_pending_approval,
    last_reply,
    load,
)
from precursor.backend.services.sub_sessions.queue import PARKED, slot_lock

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class Rest:
    """What a child's rest (or park) recorded, for the reporting that follows."""

    recorded: bool
    parent: str | None
    found: bool = True


_EXCERPT_CHARS = 1500
# Agent run states a resting child can end in, as the outcome the parent reads.
_AGENT_OUTCOME = {
    "idle": "idle",
    "completed": "idle",
    "waiting": "idle",
    "failed": "failed",
    "blocked": "blocked",
    "cancelled": "cancelled",
    "interrupted": "failed",
}
_AGENT_BUSY = frozenset({"pending", "running", "needs_approval"})
# Pending notices: a finished child, or one waiting for the user's approval.
DELIVERABLE = ("pending", "approval")


async def child_rested(public_id: str, outcome: str) -> None:
    """Record how the child's run ended and hand it back if its parent asked."""
    await after_rest(await record_rest(public_id, outcome))


async def record_rest(public_id: str, outcome: str) -> Rest:
    """Mark the started child done. A turn records this before it frees its
    conversation: a send right after must not be the run marked done."""
    if runner.stopping():
        return Rest(False, None)
    async with SessionLocal() as session:
        rest = await _rest_row(session, public_id, outcome)
        await session.commit()
        return rest


async def _rest_row(session: AsyncSession, public_id: str, outcome: str) -> Rest:
    """``record_rest`` in the caller's transaction."""
    row = (
        await session.execute(select(SubSession).where(SubSession.child_public_id == public_id))
    ).scalar_one_or_none()
    if row is None or row.state != "started":
        return Rest(False, None)
    parent = row.parent_public_id
    handback = None if parent is None else ("pending" if row.notify_parent else "skipped")
    # Conditional, so two reporters of one rest (the agent seam and the
    # orphan sweep, say) can't both hand it back.
    done = await session.execute(
        update(SubSession)
        .where(SubSession.id == row.id, SubSession.state == "started")
        .values(
            state="done",
            outcome=outcome,
            finished_at=utcnow(),
            approval_notified=False,
            handback_status=handback,
        )
    )
    return Rest(rowcount(done) == 1, parent)


async def after_rest(rest: Rest) -> None:
    """Hand the recorded rest back, then start the queued sub-sessions a freed
    run slot lets through: this turn's too, when it was not a sub-session (a
    report turn, a send outside a tree)."""
    from precursor.backend.services.sub_sessions import queue

    if runner.stopping():
        return
    if rest.recorded:
        await publish_sub_session_changed(rest.parent)
        if rest.parent is not None:
            await deliver(rest.parent)
    await queue.start_queued()


async def child_parked(public_id: str) -> None:
    """A chat or topic child's turn parked on a tool approval: it still works.

    The parent hears once that it waits for the user; the turn the user's
    answer resumes is settled by the ticker when it ends.
    """
    await after_park(await record_park(public_id))


async def record_park(public_id: str) -> Rest:
    """Mark the child parked; ``recorded`` when its parent is to be told."""
    async with SessionLocal() as session:
        row = (
            await session.execute(select(SubSession).where(SubSession.child_public_id == public_id))
        ).scalar_one_or_none()
        if row is None or row.state != "started":
            return Rest(False, None, found=False)
        row.outcome = PARKED
        parent = row.parent_public_id
        tell = parent is not None and row.notify_parent and not row.approval_notified
        if tell:
            row.approval_notified, row.handback_status = True, "approval"
        await session.commit()
        return Rest(tell, parent)


async def after_park(park: Rest) -> None:
    if not park.found:
        return
    await publish_sub_session_changed(park.parent)
    if park.recorded and park.parent is not None:
        await deliver(park.parent)


async def on_agent_run_rest(run_id: int) -> None:
    """The agent completion seam: an agent's run reached a resting state.

    As a child it reports back; as a parent it may now take its pending notices.
    """
    async with SessionLocal() as session:
        run = await session.get(AgentRun, run_id)
        agent = await session.get(AgentSession, run.agent_id) if run else None
    if run is None or agent is None:
        return
    # Its slot frees first, so the queued children child_rested starts can use it.
    runner.agent_rested(agent.public_id)
    dispatched = clear_dispatch(agent.public_id)
    outcome = _AGENT_OUTCOME.get(run.status)
    if outcome is not None:
        await child_rested(agent.public_id, outcome)
    if dispatched:
        # As a parent, it may have notices that waited for this run.
        await deliver(agent.public_id)


async def _hold_parent(
    session: AsyncSession, parent: Conversation, held: contextlib.AsyncExitStack
) -> bool:
    """Reserve the parent for its hand-back turn; False while it is busy."""
    if isinstance(parent.row, AgentSession):
        from precursor.backend.services.agents.manager import get_agent_manager

        if dispatch_pending(parent.public_id):
            return False
        await session.refresh(parent.row)
        return get_agent_manager().ready and parent.row.status not in _AGENT_BUSY
    # A turn parked on an approval resumes when the user answers: a hand-back
    # turn now would run alongside it.
    if await has_pending_approval(session, parent):
        return False
    try:
        held.enter_context(turn_lifecycle.reserved(parent.kind, parent.id))  # type: ignore[arg-type]
    except turn_lifecycle.TurnBusy:
        return False
    return True


async def _line(session: AsyncSession, row: SubSession) -> str:
    child = await load(session, row.child_public_id)
    if child is None:
        return f"- A sub-session ({row.child_kind}) was deleted before it could report back."
    head = f"- **{child.title}** ({child.kind}, conversation_id `{child.public_id}`)"
    if row.handback_status == "approval":
        return f"{head} waits for the user's approval of a tool call: {child.url}"
    reply = (await last_reply(session, child)).strip()
    if len(reply) > _EXCERPT_CHARS:
        reply = reply[:_EXCERPT_CHARS].rstrip() + "… (read_session for the rest)"
    body = "\n\n  ".join(reply.splitlines()) if reply else "(no reply)"
    return f"{head} finished ({row.outcome}):\n\n  {body}"


def _notice(lines: list[str]) -> str:
    many = len(lines) > 1
    head = "↩ Sub-sessions report back" if many else "↩ Sub-session report"
    return f"{head} (automatic message, not from the user):\n\n" + "\n".join(lines)


async def deliver(parent_public_id: str) -> bool:
    """Send the parent its pending notices in one turn, unless it is busy."""
    if runner.stopping():
        return False
    outcome = await _deliver(parent_public_id)
    if isinstance(outcome, Rest):
        # It answered its last report before the app stopped: that turn ended,
        # so it rested (its own parent hears of it), then takes newer reports.
        await after_rest(outcome)
        outcome = await _deliver(parent_public_id)
    return outcome == "started"


async def _deliver(parent_public_id: str) -> Literal["started", "none"] | Rest:
    # Under the slot lock, like every other turn start: a send to the parent
    # can't start it between the busy check and this turn's start.
    async with slot_lock, SessionLocal() as session, contextlib.AsyncExitStack() as held:
        parent = await load(session, parent_public_id)
        if parent is None:
            # Deleted: a delivery it was owed goes with it.
            await durable_turns.drop(session, ref=parent_public_id)
        elif not await _hold_parent(session, parent, held):
            return "none"
        elif not delivery.durable(parent):
            owed = await delivery.agent_notice(session, parent)
            if owed is not None:
                return await _resend_to_agent(session, parent, owed)
        # The app stopped during the parent's turn on its last notice.
        recovery = await _recover(session, parent, parent_public_id)
        if recovery.notice is not None and parent is not None:
            # Working again, as on the first delivery: its own parent waits for it.
            await _restart_parent_link(session, parent_public_id)
            await session.commit()
            text, message_id = recovery.notice
            started = runner.start_turn(
                parent, text, message_kind=MESSAGE_KIND_SUB_SESSION, user_message_id=message_id
            )
            return "started" if started else "none"
        if recovery.answered:
            # Recorded while the parent is still held: a send to it right after
            # starts a turn that is not the one marked done.
            rest = await _rest_row(session, parent_public_id, "idle")
            await session.commit()
            return rest
        lines = await _ack_rows(session, parent, parent_public_id)
        stored: int | None = None
        notice_id: str | None = None
        if parent is not None and lines:
            await _restart_parent_link(session, parent_public_id)
            if delivery.durable(parent):
                stored = await delivery.stage_notice(session, parent, _notice(lines))
            else:
                notice_id = await delivery.stage_agent_notice(session, parent, _notice(lines))
        await session.commit()
        if parent is None or not lines:
            return "none"
        runner.start_turn(
            parent,
            _notice(lines),
            message_kind=MESSAGE_KIND_SUB_SESSION,
            user_message_id=stored,
            notice_id=notice_id,
        )
    if stored is not None:
        await durable_turns.announce(parent.kind, parent.id)  # type: ignore[arg-type]
    await publish_sub_session_changed(parent_public_id)
    return "started"


async def _resend_to_agent(
    session: AsyncSession, parent: Conversation, owed: delivery.AgentNotice
) -> Literal["started", "none"]:
    """Its last notice first: on its way, it waits; cut by a stop, it goes again."""
    state, row = owed
    if state == "sending":
        return "none"
    # Working again, as on the first delivery: its own parent waits for it.
    await _restart_parent_link(session, parent.public_id)
    await session.commit()
    started = runner.start_turn(parent, row.prompt or "", notice_id=row.message_public_id)
    return "started" if started else "none"


async def _recover(
    session: AsyncSession, parent: Conversation | None, parent_public_id: str
) -> delivery.Recovery:
    if parent is None or not delivery.durable(parent):
        return delivery.Recovery()
    row = await delivery.in_flight(session, parent)
    if row is None:
        return delivery.Recovery()
    return await delivery.recover(session, row)


async def _ack_rows(
    session: AsyncSession, parent: Conversation | None, parent_public_id: str
) -> list[str]:
    """Acknowledge the parent's pending notices; the lines to tell it."""
    # A deleted parent's reports are dropped.
    rows = (
        await session.execute(
            select(SubSession)
            .where(
                SubSession.parent_public_id == parent_public_id,
                SubSession.handback_status.in_(DELIVERABLE),
            )
            .order_by(SubSession.finished_at, SubSession.id)
        )
    ).scalars()
    status = "delivered" if parent else "skipped"
    lines = []
    for row in list(rows):
        line = await _line(session, row) if parent else ""
        # Acknowledge the notice read, not a newer one a child wrote since
        # (an approval notice turning into its result stays pending).
        acked = await session.execute(
            update(SubSession)
            .where(SubSession.id == row.id, SubSession.handback_status == row.handback_status)
            .values(handback_status=status)
            .execution_options(synchronize_session=False)
        )
        if rowcount(acked) == 1 and line:
            lines.append(line)
    return lines


async def _restart_parent_link(session: AsyncSession, parent_public_id: str) -> None:
    """A parent that is itself a sub-session works again: its own parent hears of it."""
    link = (
        await session.execute(
            select(SubSession).where(SubSession.child_public_id == parent_public_id)
        )
    ).scalar_one_or_none()
    if link is not None and link.state == "done":
        link.state, link.outcome, link.finished_at = "started", None, None
        link.handback_status = None


async def flag_approvals(session: AsyncSession) -> set[str]:
    """Mark children newly waiting on an approval; the parents to deliver to."""
    from precursor.backend.services.sub_sessions.common import status_of

    rows = await session.execute(
        select(SubSession).where(
            SubSession.state == "started",
            SubSession.notify_parent.is_(True),
            SubSession.approval_notified.is_(False),
            SubSession.parent_public_id.is_not(None),
        )
    )
    parents: set[str] = set()
    for row in rows.scalars():
        child = await load(session, row.child_public_id)
        if child is not None and await status_of(session, child, row) == "needs_approval":
            row.approval_notified = True
            row.handback_status = "approval"
            parents.add(row.parent_public_id or "")
    await session.commit()
    return parents - {""}

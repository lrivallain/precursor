"""Start and stop the turns of a sub-session (or of a parent being handed a result).

A chat or topic turn runs as a background task in the app's loop, registered
with ``turn_lifecycle`` so Stop and clear-history cancel it like any other; when
it ends, the hand-back records the outcome. An agent goes through its manager,
whose completion seam reports back (``handback.on_agent_run_rest``).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.models import AgentSession
from precursor.backend.services import turn_lifecycle
from precursor.backend.services.events import broadcast_events
from precursor.backend.services.sub_sessions import delivery

if TYPE_CHECKING:
    from precursor.backend.services.sub_sessions.handback import Rest
from precursor.backend.services.sub_sessions.common import (
    Conversation,
    Kind,
    dispatch_pending,
    mark_dispatched,
)

logger = logging.getLogger(__name__)

# Held so the turns started here are not garbage-collected mid-run; each maps
# to its conversation's public id, for the run-slot count.
_TASKS: dict[asyncio.Task[None], str] = {}
# Tasks whose turn ended and that only report it now: they hold no run slot.
_REPORTING: set[asyncio.Task[object]] = set()
# Agents sent a turn here, until their run rests (``agent_rested``).
_AGENTS: set[str] = set()
# Set while the app stops: a cancelled turn then reports nothing and starts
# nothing; its row stays started and the next start settles it.
_stopping = False
_AGENT_BUSY = ("pending", "running", "needs_approval")


def start_turn(
    conv: Conversation,
    prompt: str,
    *,
    message_kind: str | None = None,
    user_message_id: int | None = None,
    notice_id: str | None = None,
) -> bool:
    """Send ``prompt`` into the conversation as a new turn, without waiting for it.

    False when nothing started: the app is stopping, or another turn holds the
    chat or topic (unless the caller reserved it, ``turn_lifecycle.reserved``).
    ``user_message_id`` runs the turn from that stored user message instead;
    ``notice_id`` is an agent's stored notice, owed until its run takes it.
    """
    from precursor.backend.services.agents.manager import get_agent_manager

    if _stopping:
        return False
    # Untagged from the requesting window, or it would drop the turn's events.
    with broadcast_events():
        if conv.kind == "agent":
            manager = get_agent_manager()
            mark_dispatched(conv.public_id)
            _AGENTS.add(conv.public_id)
            status = getattr(conv.row, "status", "")
            send: Awaitable[None]
            if status == "waiting":
                # An armed agent starts its task; a message other than that task
                # (a queued spawn's brief is the task itself) rides along.
                task_prompt = getattr(conv.row, "task_prompt", "") or ""
                extra = None if prompt.strip() == task_prompt.strip() else prompt
                send = manager.start_task(conv.id, extra)
            else:
                send = manager.send_message(conv.id, prompt)
            if notice_id is not None:
                send = delivery.sent_to_agent(send, notice_id)
            manager.enqueue(send)
            return True
        if turn_lifecycle.holds(conv.kind, conv.id):
            _start_task(conv, prompt, message_kind, user_message_id)
            return True
        try:
            with turn_lifecycle.reserved(conv.kind, conv.id):
                _start_task(conv, prompt, message_kind, user_message_id)
        except turn_lifecycle.TurnBusy:
            return False
    return True


def _start_task(
    conv: Conversation, prompt: str, message_kind: str | None, user_message_id: int | None
) -> None:
    task = asyncio.create_task(
        _run_and_report(conv.kind, conv.id, conv.public_id, prompt, message_kind, user_message_id),
        name=f"sub-session-{conv.kind}-{conv.id}",
    )
    turn_lifecycle.track(conv.kind, conv.id, task)  # type: ignore[arg-type]
    _TASKS[task] = conv.public_id
    task.add_done_callback(lambda done: _TASKS.pop(done, None))


def live_ids() -> set[str]:
    """Chats and topics running a turn started here."""
    return {p for task, p in _TASKS.items() if not task.done() and task not in _REPORTING}


def agent_rested(public_id: str) -> None:
    _AGENTS.discard(public_id)


async def live_agents(session: AsyncSession) -> set[str]:
    """Agents sent a turn here and still working on it; the rest are forgotten,
    so a completion seam that never fired can't hold a slot forever."""
    if not _AGENTS:
        return set()
    found = await session.execute(
        select(AgentSession.public_id).where(
            AgentSession.public_id.in_(_AGENTS), AgentSession.status.in_(_AGENT_BUSY)
        )
    )
    busy = set(found.scalars()) | {p for p in _AGENTS if dispatch_pending(p)}
    _AGENTS.intersection_update(busy)
    return busy


async def _run_and_report(
    kind: Kind,
    row_id: int,
    public_id: str,
    prompt: str,
    message_kind: str | None,
    user_message_id: int | None,
) -> None:
    from precursor.backend.services.turn import run_container_turn

    try:
        result = await run_container_turn(
            kind,  # type: ignore[arg-type]
            row_id,
            prompt,
            message_kind=message_kind,
            sub_session=True,
            user_message_id=user_message_id,
        )
        outcome = "parked" if result.awaiting_approval else "idle"
    except asyncio.CancelledError:
        if _stopping:
            _reporting(kind, row_id)
        else:
            with contextlib.suppress(Exception):
                await _finish(kind, row_id, public_id, user_message_id, "cancelled")
        raise
    except Exception:
        logger.exception("Sub-session turn in %s %s failed", kind, row_id)
        outcome = "failed"
    await _finish(kind, row_id, public_id, user_message_id, outcome)


async def _finish(
    kind: Kind, row_id: int, public_id: str, user_message_id: int | None, outcome: str
) -> None:
    """Record how the turn ended while it still holds its conversation, then free
    it and report: a send right after can't be the run recorded as ended."""
    from precursor.backend.services.sub_sessions import handback

    record = asyncio.ensure_future(_record(kind, row_id, public_id, user_message_id, outcome))
    try:
        recorded = await asyncio.shield(record)
    except asyncio.CancelledError:
        # Stopped while recording: the record still lands (the ticker hands a
        # pending report back), so the run is never swept as failed. Shielded
        # again on every wait: a second Stop must not cancel the record itself.
        while not record.done():
            with contextlib.suppress(asyncio.CancelledError):
                await asyncio.shield(record)
        if not record.cancelled() and record.exception() is not None:
            logger.error(
                "Recording the end of %s %s failed", kind, row_id, exc_info=record.exception()
            )
        _reporting(kind, row_id)
        raise
    _reporting(kind, row_id)
    if outcome == "parked":
        await handback.after_park(recorded)
    else:
        await handback.after_rest(recorded)


async def _record(
    kind: Kind, row_id: int, public_id: str, user_message_id: int | None, outcome: str
) -> Rest:
    from precursor.backend.services.sub_sessions import handback

    await _settle(kind, row_id, user_message_id)
    if outcome == "parked":
        # Parked on the user's approval: still working. The resumed turn ends
        # outside this task; the ticker settles it then (queue.settle_orphans).
        return await handback.record_park(public_id)
    return await handback.record_rest(public_id, outcome)


def _reporting(kind: Kind, row_id: int) -> None:
    # The turn is over: what is left of the task reports it, holding neither a
    # run slot nor the conversation.
    task = asyncio.current_task()
    if task is not None:
        _REPORTING.add(task)
        task.add_done_callback(_REPORTING.discard)
        turn_lifecycle.untrack(kind, row_id, task)  # type: ignore[arg-type]


async def _settle(kind: Kind, row_id: int, user_message_id: int | None) -> None:
    """The parent's turn on its children's reports ended (stopped or parked too):
    it is owed no more. Not on shutdown, so the next start runs the turn again
    from the stored notice (``delivery.recover``)."""
    from precursor.backend.services.sub_sessions import delivery

    if user_message_id is not None and not _stopping:
        await delivery.settle(kind, row_id, user_message_id)


async def stop(conv: Conversation) -> None:
    """Stop the conversation's running turn or agent run."""
    if conv.kind == "agent":
        from precursor.backend.services.agents.manager import get_agent_manager

        await get_agent_manager().cancel(conv.id)
        agent_rested(conv.public_id)
        return
    from precursor.backend.db import SessionLocal
    from precursor.backend.services import approvals, durable_turns
    from precursor.backend.services.events import publish_approval_changed
    from precursor.backend.services.sub_sessions import handback

    async with SessionLocal() as session:
        owed = await durable_turns.find(session, conv.kind, conv.id)
    ran = await turn_lifecycle.cancel_running_turns(conv.kind, conv.id)
    if owed is not None:
        # The turn a stop cut short is never run again now; only that one: a
        # delivery started while the cancel unwound is still owed.
        async with SessionLocal() as session:
            await durable_turns.drop(session, row=owed)
            await session.commit()
    if not ran:
        # Nothing was running to record the stop (the app stopped in its turn):
        # its own parent hears "cancelled" instead of the orphan sweep's "failed".
        from precursor.backend.services.sub_sessions.queue import slot_lock

        # Under the slot lock, like every start: a send, delivery or queued start
        # that reserved the conversation meanwhile is a new run recording its own end.
        async with slot_lock:
            if turn_lifecycle.is_busy(conv.kind, conv.id):
                rest = handback.Rest(False, None)
            else:
                rest = await handback.record_rest(conv.public_id, "cancelled")
        # Outside the lock: the report takes it.
        await handback.after_rest(rest)
    # A turn parked on an approval has no task: settle its cards, or answering
    # one later would resume the cancelled work.

    async with SessionLocal() as session:
        settled = await approvals.abandon_open(session, conv.kind, conv.id)
    if settled:
        if conv.kind == "topic":
            await publish_approval_changed(topic_id=conv.id)
        else:
            await publish_approval_changed(chat_id=conv.id)


async def shutdown() -> None:
    """Cancel the turns still running: their MCP clients close right after."""
    global _stopping
    # Left set until the next start (``resume``): the agent manager and the MCP
    # clients stop after this, and a turn ending meanwhile must not report.
    _stopping = True
    turns = [t for t in list(_TASKS) if not t.done()]
    for task in turns:
        task.cancel()
    if turns:
        await asyncio.wait(turns, timeout=10)


def resume() -> None:
    """Start reporting and starting turns again (the ticker's start)."""
    global _stopping
    _stopping = False


def stopping() -> bool:
    return _stopping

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

from precursor.backend.services import turn_lifecycle
from precursor.backend.services.events import broadcast_events
from precursor.backend.services.sub_sessions.common import Conversation, Kind, mark_dispatched

logger = logging.getLogger(__name__)

# Held so the turns started here are not garbage-collected mid-run.
_TASKS: set[asyncio.Task[None]] = set()
# Set while the app stops: a cancelled turn then reports nothing and starts
# nothing; its row stays started and the next start settles it.
_stopping = False


def start_turn(conv: Conversation, prompt: str, *, message_kind: str | None = None) -> None:
    """Send ``prompt`` into the conversation as a new turn, without waiting for it."""
    from precursor.backend.services.agents.manager import get_agent_manager

    if _stopping:
        return
    # Untagged from the requesting window, or it would drop the turn's events.
    with broadcast_events():
        if conv.kind == "agent":
            manager = get_agent_manager()
            mark_dispatched(conv.public_id)
            status = getattr(conv.row, "status", "")
            if status == "waiting":
                # An armed agent starts its task; a message other than that task
                # (a queued spawn's brief is the task itself) rides along.
                task_prompt = getattr(conv.row, "task_prompt", "") or ""
                extra = None if prompt.strip() == task_prompt.strip() else prompt
                manager.enqueue(manager.start_task(conv.id, extra))
            else:
                manager.enqueue(manager.send_message(conv.id, prompt))
            return
        task = asyncio.create_task(
            _run_and_report(conv.kind, conv.id, conv.public_id, prompt, message_kind),
            name=f"sub-session-{conv.kind}-{conv.id}",
        )
    turn_lifecycle.track(conv.kind, conv.id, task)
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)


async def _run_and_report(
    kind: Kind, row_id: int, public_id: str, prompt: str, message_kind: str | None
) -> None:
    from precursor.backend.services.sub_sessions import handback
    from precursor.backend.services.turn import run_container_turn

    try:
        result = await run_container_turn(
            kind,  # type: ignore[arg-type]
            row_id,
            prompt,
            message_kind=message_kind,
            sub_session=True,
        )
    except asyncio.CancelledError:
        if not _stopping:
            with contextlib.suppress(Exception):
                await handback.child_rested(public_id, "cancelled")
        raise
    except Exception:
        logger.exception("Sub-session turn in %s %s failed", kind, row_id)
        await handback.child_rested(public_id, "failed")
        return
    if result.awaiting_approval:
        # Parked on the user's approval: still working. The resumed turn ends
        # outside this task; the ticker settles it then (queue.settle_orphans).
        await handback.child_parked(public_id)
        return
    await handback.child_rested(public_id, "idle")


async def stop(conv: Conversation) -> None:
    """Stop the conversation's running turn or agent run."""
    if conv.kind == "agent":
        from precursor.backend.services.agents.manager import get_agent_manager

        await get_agent_manager().cancel(conv.id)
        return
    await turn_lifecycle.cancel_running_turns(conv.kind, conv.id)
    # A turn parked on an approval has no task: settle its cards, or answering
    # one later would resume the cancelled work.
    from precursor.backend.db import SessionLocal
    from precursor.backend.services import approvals
    from precursor.backend.services.events import publish_approval_changed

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
    turns = [t for t in _TASKS if not t.done()]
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

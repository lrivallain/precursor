"""Spawn a conversation for a parent, send to it, cancel it: the limits and the queue."""

from __future__ import annotations

import contextlib
from typing import Any
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.clock import utcnow
from precursor.backend.models import Chat, SubSession
from precursor.backend.schemas import TopicCreate
from precursor.backend.services import roles as roles_service
from precursor.backend.services import topic_create, turn_lifecycle
from precursor.backend.services.events import publish_chat_changed, publish_sub_session_changed
from precursor.backend.services.slugs import allocate_unique_slug
from precursor.backend.services.sub_session_settings import (
    SubSessionLimits,
    resolve_sub_session_limits,
)
from precursor.backend.services.sub_sessions import budget, runner
from precursor.backend.services.sub_sessions.common import (
    BUSY,
    Conversation,
    Kind,
    SubSessionError,
    is_working,
    last_cursor,
    lineage,
    load,
    require,
    status_of,
)
from precursor.backend.services.sub_sessions.queue import PARKED, slot_lock

_TITLE_MAX = 200
_DERIVED_TITLE_MAX = 60
_AGENT_MAX_STEPS = 12


async def running_count(session: AsyncSession) -> int:
    """Conversations holding a run slot: started children (parked ones included)
    and every turn the sub-session tools started (hand-backs, sends outside a
    tree), each counted once."""
    found = await session.execute(
        select(SubSession.child_public_id).where(SubSession.state == "started")
    )
    return len(set(found.scalars()) | runner.live_ids() | await runner.live_agents(session))


async def _active_children(session: AsyncSession, parent_public_id: str) -> int:
    found = await session.execute(
        select(func.count(SubSession.id)).where(
            SubSession.parent_public_id == parent_public_id,
            SubSession.state.in_(("queued", "started")),
        )
    )
    return int(found.scalar_one())


def _title(title: str | None, prompt: str) -> str:
    if given := (title or "").strip():
        return given[:_TITLE_MAX]
    # No title: the brief's opening words, cut at a word, not the whole brief.
    words = " ".join(prompt.split())
    if len(words) <= _DERIVED_TITLE_MAX:
        return words or "Sub-session"
    return words[:_DERIVED_TITLE_MAX].rsplit(" ", 1)[0].rstrip(",.;:") + "…"


async def _create(
    session: AsyncSession,
    kind: Kind,
    *,
    title: str,
    prompt: str,
    model: str | None,
    role: str | None,
    start: bool,
    parent: Conversation | None,
) -> Conversation:
    role = await roles_service.require_role(session, role)
    if kind == "topic":
        # A topic spawned by a topic sits under it in the topic tree.
        parent_id = parent.id if parent is not None and parent.kind == "topic" else None
        row: Any = await topic_create.create_topic(
            session, TopicCreate(title=title, role=role, parent_id=parent_id)
        )
    elif kind == "chat":
        slug = await allocate_unique_slug(session, uuid4().hex, Chat)
        row = Chat(title=title, slug=slug, role=role)
        session.add(row)
        await session.commit()
        await publish_chat_changed(row.id)
    else:
        from precursor.backend.services.agents.spawn import require_runtime, spawn_agent

        await require_runtime(session)
        row = await spawn_agent(
            session,
            title=title,
            task_prompt=prompt,
            model=model,
            topic_id=None,
            chat_id=None,
            role=role,
            mcp_servers=None,
            autonomy_enabled=False,
            max_steps=_AGENT_MAX_STEPS,
            approval_policy=None,
            token_budget=None,
            max_retries=0,
            blueprint_id=None,
            start=start,
        )
    return Conversation(kind, row.id, row.public_id, row.title or title, row)


async def _check_parent(
    session: AsyncSession, parent: Conversation, limits: SubSessionLimits
) -> tuple[int, str]:
    """The new child's depth and root, or a refusal naming the limit hit."""
    if not await is_working(session, parent):
        # Only a conversation in the middle of a turn spawns: the caller names
        # itself. This keeps a child from naming another conversation as its
        # parent to start a tree past the depth limit.
        raise SubSessionError(
            f"{parent.kind} {parent.public_id!r} is not running a turn: pass the id of the "
            "conversation you are in as parent_conversation_id."
        )
    parent_row = await lineage(session, parent.public_id)
    depth = parent_row.depth + 1 if parent_row else 1
    if depth > limits.max_depth:
        raise SubSessionError(
            f"Sub-session depth limit reached ({limits.max_depth}): this conversation "
            "may not spawn further (setting sub_sessions_max_depth)."
        )
    if await _active_children(session, parent.public_id) >= limits.max_children:
        raise SubSessionError(
            f"This conversation already has {limits.max_children} sub-sessions working "
            "(setting sub_sessions_max_children). Wait for one to finish or cancel one."
        )
    root = parent_row.root_public_id if parent_row else parent.public_id
    return depth, root


async def spawn(
    session: AsyncSession,
    *,
    kind: Kind,
    prompt: str,
    title: str | None = None,
    parent_public_id: str | None = None,
    model: str | None = None,
    role: str | None = None,
    notify_parent: bool = True,
) -> tuple[Conversation, SubSession]:
    """Create the child, link it to its parent and start (or queue) its first turn."""
    if not prompt.strip():
        raise SubSessionError("prompt must not be empty")
    # The limits are checked and the slot taken under one lock, or concurrent
    # spawns (parallel tool calls) would all see the same free slots.
    async with slot_lock:
        conv, row, slot = await _spawn_locked(
            session,
            kind=kind,
            prompt=prompt,
            title=title,
            parent_public_id=parent_public_id,
            model=model,
            role=role,
            notify_parent=notify_parent,
        )
        if slot and kind != "agent":
            runner.start_turn(conv, prompt)
    await publish_sub_session_changed(row.parent_public_id)
    return conv, row


async def _spawn_locked(
    session: AsyncSession,
    *,
    kind: Kind,
    prompt: str,
    title: str | None,
    parent_public_id: str | None,
    model: str | None,
    role: str | None,
    notify_parent: bool,
) -> tuple[Conversation, SubSession, bool]:
    limits = await resolve_sub_session_limits(session)
    parent = await require(session, parent_public_id) if parent_public_id else None
    depth, root = await _check_parent(session, parent, limits) if parent else (1, "")
    if root:
        await budget.check(session, root, limits)
    slot = await running_count(session) < limits.max_running
    try:
        conv = await _create(
            session,
            kind,
            title=_title(title, prompt),
            prompt=prompt,
            model=model,
            role=role,
            start=slot,
            parent=parent,
        )
    except HTTPException as exc:
        raise SubSessionError(str(exc.detail)) from exc
    row = SubSession(
        child_public_id=conv.public_id,
        child_kind=kind,
        parent_public_id=parent.public_id if parent else None,
        parent_kind=parent.kind if parent else None,
        root_public_id=root or conv.public_id,
        depth=depth,
        notify_parent=notify_parent and parent is not None,
        state="started" if slot else "queued",
        prompt=None if slot else prompt,
        turns=1,
    )
    session.add(row)
    await session.commit()
    return conv, row, slot


def _rearm(row: SubSession, *, notify: bool) -> None:
    row.notify_parent = notify and row.parent_public_id is not None
    row.outcome = None
    row.handback_status = None
    row.approval_notified = False
    row.finished_at = None


async def send(
    session: AsyncSession,
    public_id: str,
    content: str,
    *,
    notify: bool = True,
    queue: bool = True,
) -> tuple[Conversation, SubSession | None, int]:
    """Send ``content`` as a new turn; returns the conversation, its link and the cursor
    to read the answer from. With ``queue=False``, a full run limit refuses a
    sub-session too instead of queueing the turn."""
    if not content.strip():
        raise SubSessionError("content must not be empty")
    async with slot_lock, contextlib.AsyncExitStack() as held:
        conv, row, cursor, start = await _send_locked(
            session, public_id, content, notify=notify, queue=queue, held=held
        )
        if start:
            runner.start_turn(conv, content)
    if row is not None:
        await publish_sub_session_changed(row.parent_public_id)
    return conv, row, cursor


async def _send_locked(
    session: AsyncSession,
    public_id: str,
    content: str,
    *,
    notify: bool,
    queue: bool = True,
    held: contextlib.AsyncExitStack,
) -> tuple[Conversation, SubSession | None, int, bool]:
    conv = await require(session, public_id)
    row = await lineage(session, public_id)
    status = await status_of(session, conv, row)
    busy = status in BUSY or status == "needs_approval"
    if not busy and conv.kind != "agent":
        # Held from here to the turn's start, so a message the user sends
        # meanwhile can't start a second turn alongside it.
        try:
            held.enter_context(turn_lifecycle.reserved(conv.kind, conv.id))
        except turn_lifecycle.TurnBusy:
            busy, status = True, "running"
    if busy:
        raise SubSessionError(
            f"busy: {conv.kind} {conv.public_id!r} is {status}. Wait for it to rest "
            "(get_session_status) before sending again."
        )
    cursor = await last_cursor(session, conv)
    limits = await resolve_sub_session_limits(session)
    full = await running_count(session) >= limits.max_running
    if full and (row is None or not queue):
        # Not a sub-session (nothing to queue it on), or the caller won't have
        # its turn queued: the run limit refuses.
        raise SubSessionError(
            f"{limits.max_running} sub-session runs are already going (setting "
            "sub_sessions_max_running). Try again once one finishes."
        )
    if row is None:
        await budget.charge_root(session, conv.public_id, limits)
        await session.commit()
        return conv, None, cursor, True
    if row.state == "done" and row.parent_public_id is not None:
        # Restarting a finished child makes it one of its parent's working ones.
        working = await _active_children(session, row.parent_public_id)
        if working >= limits.max_children:
            raise SubSessionError(
                f"Its parent already has {limits.max_children} sub-sessions working "
                "(setting sub_sessions_max_children). Wait for one to finish or cancel one."
            )
    await budget.check(session, row.root_public_id, limits)
    row.turns += 1
    _rearm(row, notify=notify)
    if full:
        row.state, row.prompt = "queued", content
    else:
        row.state = "started"
    await session.commit()
    return conv, row, cursor, not full


async def arm_notify(session: AsyncSession, public_id: str) -> SubSession:
    """Hand the current run's result back after all (a ``wait`` that timed out)."""
    row = await lineage(session, public_id)
    if row is None or row.parent_public_id is None:
        raise SubSessionError(f"{public_id!r} is not a sub-session with a parent.")
    row.notify_parent = True
    # The caller saw the state it stopped waiting on: no separate approval notice.
    row.approval_notified = True
    # Finished while the caller waited (and so was not going to be told).
    if row.state == "done" and row.handback_status in (None, "skipped"):
        row.handback_status = "pending"
    await session.commit()
    return row


async def _descendants(session: AsyncSession, public_id: str) -> list[SubSession]:
    found: list[SubSession] = []
    frontier = [public_id]
    while frontier:
        rows = await session.execute(
            select(SubSession).where(SubSession.parent_public_id.in_(frontier))
        )
        batch = list(rows.scalars())
        found.extend(batch)
        frontier = [r.child_public_id for r in batch]
    return found


async def cancel(session: AsyncSession, public_id: str, *, cascade: bool = True) -> list[str]:
    """Stop the conversation (and its descendants); nobody is told, the caller asked."""
    async with slot_lock:
        _conv, rows, targets = await _cancel_rows(session, public_id, cascade=cascade)
    # Outside the lock: a stopped turn's own report path takes it.
    for target in targets:
        await runner.stop(target)
    for parent in {r.parent_public_id for r in rows}:
        await publish_sub_session_changed(parent)
    return [t.public_id for t in targets]


async def _cancel_rows(
    session: AsyncSession, public_id: str, *, cascade: bool
) -> tuple[Conversation, list[SubSession], list[Conversation]]:
    conv = await require(session, public_id)
    rows = [r for r in [await lineage(session, public_id)] if r is not None]
    if cascade:
        rows.extend(await _descendants(session, public_id))
    targets: list[Conversation] = [conv]
    for row in rows:
        row.notify_parent = False
        if row.handback_status in ("pending", "approval"):
            # A report not yet delivered would wake the parent after all.
            row.handback_status = "skipped"
        child = (
            conv if row.child_public_id == public_id else await load(session, row.child_public_id)
        )
        settle_now = row.child_kind == "agent" or row.outcome == PARKED
        if row.state == "queued" or (row.state == "started" and settle_now):
            # Settled here: a queued child never ran, cancelling an agent does
            # not pass through its completion seam, and a turn parked on an
            # approval has no task to cancel; their slots would stay taken.
            was_started = row.state == "started"
            row.state, row.prompt, row.outcome = "done", None, "cancelled"
            row.finished_at = utcnow()
            row.handback_status = "skipped" if row.parent_public_id else None
            if was_started and child is not None and child is not conv:
                targets.append(child)
        elif child is not None and child is not conv:
            targets.append(child)
    await session.commit()
    return conv, rows, targets

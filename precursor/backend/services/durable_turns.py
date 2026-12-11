"""Headless turns that survive a restart (#587).

A starter that consumes a trigger (a wakeup, a sub-session's report) stores the
turn's user message and a ``PendingTurn`` in the same commit (``stage``), runs
the turn from the stored message (``run_container_turn(user_message_id=)``)
and ``clear``s the row when the turn ends. A row left by a stop is recovered
by its source: ``outcome`` says whether to run the turn again or drop the row.
"""

from __future__ import annotations

from typing import Literal

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.db import SessionLocal
from precursor.backend.models import Message, MessageRole, PendingTurn
from precursor.backend.services.retention_sweep import rowcount

Kind = Literal["topic", "chat"]
# "rerun": nothing answered the message; "answered": a final answer ended the
# turn; "cut": the turn was cut short mid-answer; "gone": the message is gone.
Outcome = Literal["rerun", "answered", "cut", "gone"]


async def stage(
    session: AsyncSession,
    kind: Kind,
    container_id: int,
    text: str,
    *,
    message_kind: str,
    source: str,
    ref: str | None = None,
) -> PendingTurn:
    """Store the turn's user message and its pending row, in the caller's transaction.

    A chat left parked on an approval is moved on from, as a headless turn does
    (``turn._user_turn``): its open approvals are settled first, so their "not
    run" rows land before the message. ``announce`` once committed.
    """
    if kind == "chat":
        from precursor.backend.services import approvals

        await approvals.abandon_open(session, kind, container_id, commit=False)
    message = Message(role=MessageRole.USER, content=text, kind=message_kind)
    if kind == "topic":
        message.topic_id = container_id
    else:
        message.chat_id = container_id
    session.add(message)
    await session.flush()
    row = PendingTurn(
        kind=kind,
        container_id=container_id,
        user_message_id=message.id,
        message_public_id=message.public_id,
        source=source,
        ref=ref,
    )
    session.add(row)
    await session.flush()
    return row


async def announce(kind: Kind, container_id: int) -> None:
    """Show a staged turn's message (and settled approvals) once committed."""
    from precursor.backend.services.events import publish_approval_changed
    from precursor.backend.services.turn_engine import publish_container_changed

    await publish_container_changed(kind, container_id)
    if kind == "chat":
        await publish_approval_changed(chat_id=container_id)


async def find(
    session: AsyncSession, kind: str, container_id: int, *, source: str | None = None
) -> PendingTurn | None:
    """The conversation's latest pending turn (of ``source``)."""
    query = select(PendingTurn).where(
        PendingTurn.kind == kind, PendingTurn.container_id == container_id
    )
    if source is not None:
        query = query.where(PendingTurn.source == source)
    found = await session.execute(query.order_by(PendingTurn.id.desc()).limit(1))
    return found.scalar_one_or_none()


async def owed(session: AsyncSession, source: str) -> list[PendingTurn]:
    """``source``'s pending turns, oldest first."""
    found = await session.execute(
        select(PendingTurn).where(PendingTurn.source == source).order_by(PendingTurn.id)
    )
    return list(found.scalars())


async def refs(session: AsyncSession, source: str) -> set[str]:
    """The keys of ``source``'s pending turns (its owners to recover)."""
    found = await session.execute(
        select(PendingTurn.ref).where(PendingTurn.source == source).distinct()
    )
    return {ref for ref in found.scalars() if ref}


async def clear(kind: str, container_id: int, user_message_id: int) -> bool:
    """The turn run from ``user_message_id`` ended: it is owed no more."""
    async with SessionLocal() as session:
        done = await session.execute(
            delete(PendingTurn).where(
                PendingTurn.kind == kind,
                PendingTurn.container_id == container_id,
                PendingTurn.user_message_id == user_message_id,
            )
        )
        await session.commit()
    return rowcount(done) > 0


async def drop(
    session: AsyncSession, *, row: PendingTurn | None = None, ref: str | None = None
) -> None:
    """Forget one pending turn, or every one of ``ref``, in the caller's transaction.

    One turn is matched by what it runs from, not its row id: a row deleted
    meanwhile may have handed its id to a newer one (SQLite reuses them).
    """
    query = delete(PendingTurn)
    if row is not None:
        query = query.where(
            PendingTurn.kind == row.kind,
            PendingTurn.container_id == row.container_id,
            PendingTurn.message_public_id == row.message_public_id,
        )
    elif ref is not None:
        query = query.where(PendingTurn.ref == ref)
    else:
        raise ValueError("drop needs row or ref")
    await session.execute(query)


async def outcome(session: AsyncSession, row: PendingTurn) -> tuple[Outcome, Message | None]:
    """What a pending turn the app stopped in left to do, with its stored message."""
    message = await session.get(Message, row.user_message_id)
    column = Message.topic_id if row.kind == "topic" else Message.chat_id
    if (
        message is None
        # Deleted, and its id reused by another message: not the one owed.
        or message.public_id != row.message_public_id
        or getattr(message, column.key) != row.container_id
    ):
        return "gone", None
    last = (
        await session.execute(
            select(Message.role, Message.tool_calls)
            .where(column == row.container_id, Message.id > message.id)
            .order_by(Message.id.desc())
            .limit(1)
        )
    ).first()
    if last is None:
        return "rerun", message
    # Only a final answer, not a tool call waiting on its results, ended the turn.
    if last.role == MessageRole.ASSISTANT and last.tool_calls is None:
        return "answered", message
    return "cut", message

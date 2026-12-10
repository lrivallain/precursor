"""Make a chat or topic parent's hand-back survive a restart.

The notice is stored in the parent's transcript in the same commit that marks
its reports ``delivering``, so a report is never lost and never written twice.
The parent's turn on it then runs from that stored message; when the turn ends
the reports are ``delivered`` (``settle``). Reports still ``delivering`` once
nothing runs (the app stopped mid-turn) are recovered: the turn runs again from
the notice if the parent never answered it, or they are settled.

Agent parents still take their notice as a plain message (follow-up in #579).
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.db import SessionLocal
from precursor.backend.models import Message, MessageRole, SubSession
from precursor.backend.services.events import publish_sub_session_changed
from precursor.backend.services.retention_sweep import rowcount
from precursor.backend.services.sub_sessions.common import (
    MESSAGE_KIND_SUB_SESSION,
    Conversation,
)

DELIVERING = "delivering"


def durable(parent: Conversation) -> bool:
    """Whether the parent's notice is stored before its turn (chats and topics)."""
    return parent.kind != "agent"


async def stage_notice(session: AsyncSession, parent: Conversation, text: str) -> int:
    """Add the notice to the parent's transcript, in the caller's transaction."""
    message = Message(
        role=MessageRole.USER,
        content=text,
        kind=MESSAGE_KIND_SUB_SESSION,
    )
    if parent.kind == "topic":
        message.topic_id = parent.id
    else:
        message.chat_id = parent.id
    session.add(message)
    await session.flush()
    return message.id


async def in_flight(session: AsyncSession, parent_public_id: str) -> bool:
    found = await session.execute(
        select(SubSession.id)
        .where(
            SubSession.parent_public_id == parent_public_id,
            SubSession.handback_status == DELIVERING,
        )
        .limit(1)
    )
    return found.first() is not None


@dataclass(frozen=True, slots=True)
class Recovery:
    """What a delivery the app stopped in leaves to do."""

    # The stored notice to run the parent's turn from again: nothing answered it.
    notice: tuple[str, int] | None = None
    # The parent's answer was saved before the stop: its turn did end.
    answered: bool = False


async def recover(session: AsyncSession, parent: Conversation) -> Recovery:
    """Run the parent's turn again from its stored notice if nothing answered
    it; otherwise settle the reports (in the caller's transaction)."""
    column = Message.topic_id if parent.kind == "topic" else Message.chat_id
    notice = (
        await session.execute(
            select(Message)
            .where(
                column == parent.id,
                Message.role == MessageRole.USER,
                Message.kind == MESSAGE_KIND_SUB_SESSION,
            )
            .order_by(Message.id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if notice is not None:
        last = (
            await session.execute(
                select(Message.role, Message.tool_calls)
                .where(column == parent.id, Message.id > notice.id)
                .order_by(Message.id.desc())
                .limit(1)
            )
        ).first()
        if last is None:
            return Recovery(notice=(notice.content, notice.id))
        # Answered, or cut short mid-answer (like any interrupted turn): only a
        # final answer, not a tool call waiting on its results, ended the turn.
        await _mark_delivered(session, parent.public_id)
        return Recovery(answered=last.role == MessageRole.ASSISTANT and last.tool_calls is None)
    # The history was cleared: nothing left to run.
    await _mark_delivered(session, parent.public_id)
    return Recovery()


async def settle(parent_public_id: str) -> None:
    """The parent's turn on its reports ended: they are delivered."""
    async with SessionLocal() as session:
        changed = await _mark_delivered(session, parent_public_id)
        await session.commit()
    if changed:
        await publish_sub_session_changed(parent_public_id)


async def _mark_delivered(session: AsyncSession, parent_public_id: str) -> bool:
    done = await session.execute(
        update(SubSession)
        .where(
            SubSession.parent_public_id == parent_public_id,
            SubSession.handback_status == DELIVERING,
        )
        .values(handback_status="delivered")
        .execution_options(synchronize_session=False)
    )
    return rowcount(done) > 0

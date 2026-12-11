"""Make a chat or topic parent's hand-back survive a restart.

The notice is stored in the parent's transcript, with a pending turn
(``durable_turns``), in the same commit that marks its reports ``delivered``:
a report is never lost and never written twice. The parent's turn runs from the
stored notice and clears the pending turn when it ends. One left by a stop is
recovered: the turn runs again if nothing answered the notice, otherwise the
pending turn is dropped.

An agent parent keeps no stored messages: its notice is stored as the pending
turn's text (``stage_agent_notice``), sent as a message, and cleared once the
agent's session accepted it (``sent_to_agent``). One left by a stop is sent
again (``agent_notice``): a report may then reach the agent twice, never not
at all.
"""

from __future__ import annotations

import uuid
from collections.abc import Awaitable
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.db import SessionLocal
from precursor.backend.models import PendingTurn
from precursor.backend.services import durable_turns
from precursor.backend.services.sub_sessions.common import (
    MESSAGE_KIND_SUB_SESSION,
    Conversation,
)

SOURCE = "sub_session"
# Agent notices this process is sending: not lost, on their way.
_SENDING: set[str] = set()


def durable(parent: Conversation) -> bool:
    """Whether the parent's notice is stored before its turn (chats and topics)."""
    return parent.kind != "agent"


async def stage_notice(session: AsyncSession, parent: Conversation, text: str) -> int:
    """Store the notice and its pending turn, in the caller's transaction."""
    row = await durable_turns.stage(
        session,
        parent.kind,  # type: ignore[arg-type]
        parent.id,
        text,
        message_kind=MESSAGE_KIND_SUB_SESSION,
        source=SOURCE,
        ref=parent.public_id,
    )
    return row.user_message_id


async def in_flight(session: AsyncSession, parent: Conversation) -> PendingTurn | None:
    """The parent's turn on its reports (an agent's notice), while it is owed."""
    return await durable_turns.find(session, parent.kind, parent.id, source=SOURCE)


@dataclass(frozen=True, slots=True)
class Recovery:
    """What a delivery the app stopped in leaves to do."""

    # The stored notice to run the parent's turn from again: nothing answered it.
    notice: tuple[str, int] | None = None
    # The parent's answer was saved before the stop: its turn did end.
    answered: bool = False


async def recover(session: AsyncSession, row: PendingTurn) -> Recovery:
    """Run the parent's turn again from its stored notice if nothing answered it;
    otherwise forget the pending turn (in the caller's transaction)."""
    outcome, message = await durable_turns.outcome(session, row)
    if outcome == "rerun" and message is not None:
        return Recovery(notice=(message.content, message.id))
    await durable_turns.drop(session, row=row)
    return Recovery(answered=outcome == "answered")


async def parents(session: AsyncSession) -> set[str]:
    """Parents with a delivery the app stopped in, to recover."""
    return await durable_turns.refs(session, SOURCE)


async def settle(kind: str, container_id: int, user_message_id: int) -> None:
    """The parent's turn on its reports ended."""
    await durable_turns.clear(kind, container_id, user_message_id)


async def stage_agent_notice(session: AsyncSession, parent: Conversation, text: str) -> str:
    """Store an agent parent's notice as its pending turn, in the caller's
    transaction; the notice's id, for ``sent_to_agent``."""
    notice_id = uuid.uuid4().hex
    session.add(
        PendingTurn(
            kind="agent",
            container_id=parent.id,
            user_message_id=0,
            message_public_id=notice_id,
            source=SOURCE,
            ref=parent.public_id,
            prompt=text,
        )
    )
    await session.flush()
    _SENDING.add(notice_id)
    return notice_id


async def sent_to_agent(send: Awaitable[None], notice_id: str) -> None:
    """Send a stored notice to the agent; once its session accepted it, it is
    owed no more. Cut by shutdown before that, it stays owed.

    A send the agent's run failed on also settles it: the run is failed, and
    sending it again would fail the same way.
    """
    try:
        await send
    finally:
        _SENDING.discard(notice_id)
    async with SessionLocal() as session:
        await session.execute(
            delete(PendingTurn).where(
                PendingTurn.kind == "agent", PendingTurn.message_public_id == notice_id
            )
        )
        await session.commit()


AgentNotice = tuple[Literal["sending", "resend"], PendingTurn]


async def agent_notice(session: AsyncSession, parent: Conversation) -> AgentNotice | None:
    """An agent parent's notice still owed: on its way, or to send again (a stop
    cut it before the agent's session accepted it)."""
    row = await in_flight(session, parent)
    if row is None:
        return None
    if row.message_public_id in _SENDING:
        return "sending", row
    _SENDING.add(row.message_public_id)
    return "resend", row

"""Make a chat or topic parent's hand-back survive a restart.

The notice is stored in the parent's transcript, with a pending turn
(``durable_turns``), in the same commit that marks its reports ``delivered``:
a report is never lost and never written twice. The parent's turn runs from the
stored notice and clears the pending turn when it ends. One left by a stop is
recovered: the turn runs again if nothing answered the notice, otherwise the
pending turn is dropped.

Agent parents still take their notice as a plain message (#587).
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.models import PendingTurn
from precursor.backend.services import durable_turns
from precursor.backend.services.sub_sessions.common import (
    MESSAGE_KIND_SUB_SESSION,
    Conversation,
)

SOURCE = "sub_session"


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
    """The parent's turn on its reports, while it is owed."""
    if not durable(parent):
        return None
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
    await durable_turns.drop(session, row_id=row.id)
    return Recovery(answered=outcome == "answered")


async def parents(session: AsyncSession) -> set[str]:
    """Parents with a delivery the app stopped in, to recover."""
    return await durable_turns.refs(session, SOURCE)


async def settle(kind: str, container_id: int, user_message_id: int) -> None:
    """The parent's turn on its reports ended."""
    await durable_turns.clear(kind, container_id, user_message_id)

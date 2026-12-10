"""What the tools and the UI read about a sub-session: its status, messages, children."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.models import SubSession
from precursor.backend.services.sub_session_settings import resolve_sub_session_limits
from precursor.backend.services.sub_sessions import budget
from precursor.backend.services.sub_sessions.common import (
    Conversation,
    last_cursor,
    lineage,
    load,
    messages_after,
    require,
    status_of,
)

MAX_READ = 100


async def describe(session: AsyncSession, conv: Conversation) -> dict[str, Any]:
    """The conversation, its status, cursor, parent and children count."""
    row = await lineage(session, conv.public_id)
    children = await session.execute(
        select(func.count(SubSession.id)).where(SubSession.parent_public_id == conv.public_id)
    )
    parent = await load(session, row.parent_public_id) if row and row.parent_public_id else None
    return {
        **conv.ref(),
        "status": await status_of(session, conv, row),
        "outcome": row.outcome if row else None,
        "last_message_id": await last_cursor(session, conv),
        "depth": row.depth if row else 0,
        "parent": parent.ref() if parent else None,
        "children": int(children.scalar_one()),
        "created_at": row.created_at if row else None,
        "tree_turns_left": await budget.left(session, conv.public_id, row),
    }


async def status(session: AsyncSession, public_id: str) -> dict[str, Any]:
    return await describe(session, await require(session, public_id))


async def read(
    session: AsyncSession, public_id: str, since: int | None, limit: int
) -> dict[str, Any]:
    conv = await require(session, public_id)
    entries = await messages_after(session, conv, since, max(1, min(limit, MAX_READ)))
    cursor = entries[-1]["id"] if entries else (since or 0)
    return {**conv.ref(), "messages": entries, "next_cursor": cursor}


async def children(session: AsyncSession, parent_public_id: str) -> list[dict[str, Any]]:
    rows = await session.execute(
        select(SubSession)
        .where(SubSession.parent_public_id == parent_public_id)
        .order_by(SubSession.created_at, SubSession.id)
    )
    found = []
    for row in rows.scalars():
        conv = await load(session, row.child_public_id)
        if conv is not None:
            found.append(await describe(session, conv))
    return found


async def may_drive(session: AsyncSession, public_id: str) -> bool:
    """Whether a headless turn of this conversation gets the session tools.

    A child under the depth limit may delegate in turn; a conversation that
    already has children may follow up on them (its hand-back turns are
    headless too). A conversation spawned without a parent (by an external
    host) never may: otherwise a child could leave its parent out and start a
    fresh tree past the depth limit.
    """
    row = await lineage(session, public_id)
    if row is not None:
        if row.parent_public_id is None:
            return False
        limits = await resolve_sub_session_limits(session)
        return row.depth < limits.max_depth
    found = await session.execute(
        select(SubSession.id).where(SubSession.parent_public_id == public_id).limit(1)
    )
    return found.first() is not None

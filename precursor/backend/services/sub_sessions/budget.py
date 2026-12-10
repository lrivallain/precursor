"""The turn budget of a sub-session tree (#579).

Every turn the sub-session tools start in a tree (a spawn, a send to one of its
children) is counted on the child's row; once the tree's sum reaches
``sub_sessions_max_tree_turns`` further ones are refused. Report turns aren't
counted, nor sends to the tree's root (it has no row of its own). Checked and
charged under ``slot_lock`` with the other limits.
"""

from __future__ import annotations

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.clock import utcnow
from precursor.backend.models import SubSession
from precursor.backend.services.sub_session_settings import (
    SubSessionLimits,
    resolve_sub_session_limits,
)
from precursor.backend.services.sub_sessions.common import SubSessionError
from precursor.backend.services.sub_sessions.delivery import DELIVERING


async def used(session: AsyncSession, root_public_id: str) -> int:
    return (await _tree(session, root_public_id))[1]


async def _tree(session: AsyncSession, root_public_id: str) -> tuple[int, int]:
    """The tree's rows and the turns they spent."""
    found = await session.execute(
        select(func.count(SubSession.id), func.coalesce(func.sum(SubSession.turns), 0)).where(
            SubSession.root_public_id == root_public_id
        )
    )
    rows, turns = found.one()
    return int(rows), int(turns)


async def check(session: AsyncSession, root_public_id: str, limits: SubSessionLimits) -> None:
    """Refuse one more turn in the tree once its budget is spent."""
    if await used(session, root_public_id) >= limits.max_tree_turns:
        raise SubSessionError(
            f"This sub-session tree has used its {limits.max_tree_turns} turns (setting "
            "sub_sessions_max_tree_turns). Finish the task with what you have, or ask the user."
        )


async def left(session: AsyncSession, public_id: str, row: SubSession | None) -> int | None:
    """Turns the conversation's tree may still start (a sub-session's, or the
    tree it is the root of); None outside a tree."""
    rows, spent = await _tree(session, row.root_public_id if row else public_id)
    if not rows:
        return None
    limits = await resolve_sub_session_limits(session)
    return max(0, limits.max_tree_turns - spent)


def tombstone(row: SubSession) -> None:
    """End the link of a child whose conversation is gone, keeping its row: the
    turns it spent still count against its tree."""
    row.state, row.prompt, row.outcome = "done", None, "cancelled"
    row.notify_parent = False
    if row.handback_status != DELIVERING:
        # Kept while its parent answers the stored report: recovery reads it.
        row.handback_status = "skipped" if row.parent_public_id else None
    row.finished_at = utcnow()

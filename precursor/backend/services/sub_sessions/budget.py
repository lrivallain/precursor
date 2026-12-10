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

from precursor.backend.models import SubSession
from precursor.backend.services.sub_session_settings import (
    SubSessionLimits,
    resolve_sub_session_limits,
)
from precursor.backend.services.sub_sessions.common import SubSessionError


async def used(session: AsyncSession, root_public_id: str) -> int:
    found = await session.execute(
        select(func.coalesce(func.sum(SubSession.turns), 0)).where(
            SubSession.root_public_id == root_public_id
        )
    )
    return int(found.scalar_one())


async def check(session: AsyncSession, root_public_id: str, limits: SubSessionLimits) -> None:
    """Refuse one more turn in the tree once its budget is spent."""
    if await used(session, root_public_id) >= limits.max_tree_turns:
        raise SubSessionError(
            f"This sub-session tree has used its {limits.max_tree_turns} turns (setting "
            "sub_sessions_max_tree_turns). Finish the task with what you have, or ask the user."
        )


async def left(session: AsyncSession, row: SubSession | None) -> int | None:
    """Turns the conversation's tree may still start; None outside a tree."""
    if row is None:
        return None
    limits = await resolve_sub_session_limits(session)
    return max(0, limits.max_tree_turns - await used(session, row.root_public_id))

"""Per-user settings of the in-app tabs (#538)."""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.services.app_settings import SettingSpec, resolve

DEFAULT_TABS_MAX_MOUNTED = 6
# One mounted tab is the active one; past a few dozen, memory is the limit.
# The settings payload schema enforces the same bounds on write.
TABS_MAX_MOUNTED_RANGE = (1, 30)


def _tab_count(raw: Any) -> int | None:
    if isinstance(raw, bool) or not isinstance(raw, (int, float)):
        return None
    lo, hi = TABS_MAX_MOUNTED_RANGE
    return max(lo, min(int(raw), hi))


async def resolve_tabs_max_mounted(session: AsyncSession) -> int:
    """How many tabs keep their view mounted; older ones are discarded to their URL."""
    return await resolve(
        session, SettingSpec("tabs_max_mounted", _tab_count, default=DEFAULT_TABS_MAX_MOUNTED)
    )

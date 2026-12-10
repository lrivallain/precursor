"""Per-user limits of MCP sub-sessions (#575): depth, children per parent, app-wide runs,
turns per tree."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.services.app_settings import SettingSpec, resolve

# key -> (default, lowest, highest). The settings payload schema enforces the
# same bounds on write.
LIMITS: dict[str, tuple[int, int, int]] = {
    "sub_sessions_max_depth": (2, 1, 5),
    "sub_sessions_max_children": (5, 1, 20),
    "sub_sessions_max_running": (3, 1, 20),
    "sub_sessions_max_tree_turns": (30, 1, 500),
}


@dataclass(frozen=True, slots=True)
class SubSessionLimits:
    max_depth: int
    max_children: int
    max_running: int
    max_tree_turns: int


def _bounded(key: str) -> SettingSpec[int]:
    default, lo, hi = LIMITS[key]

    def validate(raw: Any) -> int | None:
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            return None
        return max(lo, min(int(raw), hi))

    return SettingSpec(key, validate, default=default)


async def resolve_sub_session_settings(session: AsyncSession) -> dict[str, int]:
    """The effective limits, keyed like the settings payload."""
    return {key: await resolve(session, _bounded(key)) for key in LIMITS}


async def resolve_sub_session_limits(session: AsyncSession) -> SubSessionLimits:
    values = await resolve_sub_session_settings(session)
    return SubSessionLimits(
        max_depth=values["sub_sessions_max_depth"],
        max_children=values["sub_sessions_max_children"],
        max_running=values["sub_sessions_max_running"],
        max_tree_turns=values["sub_sessions_max_tree_turns"],
    )

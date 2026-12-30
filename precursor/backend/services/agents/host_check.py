"""Where an agent or a workflow step runs, as the user sets it (#703, v3d).

This gateway (no satellite), or a paired satellite and an absolute folder
there. The satellite itself decides whether agents may run in that folder
(its ``agents`` roots): this only refuses what can't be right anywhere.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.schemas.agent import ABSOLUTE_PATH
from precursor.backend.services.remote_access import sessions as remote_sessions


class HostError(ValueError):
    """Why the host can't be set; shown as it is."""


async def checked_host(
    session: AsyncSession, satellite: str | None, folder: str | None, what: str = ""
) -> tuple[str | None, str | None]:
    """``(satellite, folder)`` to store; ``(None, None)`` for this gateway.

    ``what`` names the step in a refusal (a workflow saves all its steps at once)."""
    if satellite is None:
        return None, None
    paired = remote_sessions.satellite_names(await remote_sessions.load(session))
    if satellite not in paired:
        raise HostError(f"{what}No satellite named '{satellite}' is paired.")
    folder = (folder or "").strip()
    if not ABSOLUTE_PATH.match(folder) or len(folder) > 4096:
        raise HostError(f"{what}Name the folder on the satellite, as an absolute path.")
    return satellite, folder


async def host_columns(
    session: AsyncSession, satellite: str | None, folder: str | None, what: str = ""
) -> dict[str, str | None]:
    """The ``satellite`` and ``satellite_folder`` columns of an agent or a step."""
    satellite, folder = await checked_host(session, satellite, folder, what)
    return {"satellite": satellite, "satellite_folder": folder}


async def step_host(session: AsyncSession, step: Any, position: int) -> dict[str, str | None]:
    """A workflow step's columns, from its input; a refusal names the step."""
    return await host_columns(
        session, step.satellite, step.satellite_folder, f"Step {position + 1}: "
    )

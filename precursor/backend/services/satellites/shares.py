"""What a satellite shares, as it says itself (read only, for the gateway's UI).

Asked over an MCP session of its own through the satellite's ``list_roots``
tool: read only, so the no-replay rule has nothing to guard. The gateway can
show it, never change it (ADR-0003 §16).
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from typing import Any

from precursor.backend.services.satellites.hub import SatelliteOffline, satellite_session

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 10.0


@dataclass(frozen=True)
class Share:
    path: str
    write: bool
    commands: bool
    agents: bool = False


@dataclass(frozen=True)
class Shares:
    online: bool
    roots: tuple[Share, ...] = ()
    error: str | None = None


def _roots(payload: Any) -> tuple[Share, ...]:
    if not isinstance(payload, dict) or not isinstance(payload.get("roots"), list):
        raise ValueError("The satellite's answer has no roots.")
    return tuple(
        Share(
            path=str(r["path"]),
            write=r.get("write") is True,
            commands=r.get("commands") is True,
            agents=r.get("agents") is True,
        )
        for r in payload["roots"]
        if isinstance(r, dict) and isinstance(r.get("path"), str)
    )


async def _ask(name: str) -> Any:
    async with satellite_session(name) as session:
        await session.initialize()
        result = await session.call_tool("list_roots", {})
        if result.is_error:
            raise ValueError("The satellite refused to list its folders.")
        return result.structured_content


async def read_shares(name: str) -> Shares:
    """Never raises: offline, or an error to show, or the roots.

    The read runs in a task of its own: when the satellite's link drops, the
    hub ends the tasks holding a session on it, and that must not end the
    route's request with it.
    """
    task = asyncio.create_task(_ask(name))
    done, _pending = await asyncio.wait({task}, timeout=TIMEOUT_SECONDS)
    if not done:
        task.cancel()
        return Shares(online=True, error="The satellite didn't answer in time; try again.")
    if task.cancelled():
        return Shares(online=False)
    exc = task.exception()
    if isinstance(exc, SatelliteOffline):
        return Shares(online=False)
    if exc is not None:
        logger.info("Could not read what satellite %s shares: %s", name, exc)
        return Shares(online=True, error="The satellite didn't say what it shares; try again.")
    try:
        return Shares(online=True, roots=_roots(task.result()))
    except ValueError:
        return Shares(online=True, error="The satellite's answer couldn't be read.")

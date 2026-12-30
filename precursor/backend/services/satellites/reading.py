"""Read-only calls to a satellite for the gateway's own pages (ADR-0003, #703).

Not a model's turn: the user looking at what a satellite shares (Remote
access) or browsing its folders (Files). Each read opens an MCP session of its
own and makes one call, of a tool the satellite marks read-only, so the
no-replay rule has nothing to guard. The read runs in a task of its own: when
the satellite's link drops, the hub ends the tasks holding a session on it,
and that must not end the page's request with it.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from precursor.backend.services.satellites.hub import SatelliteOffline, satellite_session

logger = logging.getLogger(__name__)

TIMEOUT_SECONDS = 10.0
READ_ONLY_TOOLS = frozenset({"list_roots", "list_dir", "read_file", "read_bytes"})


class ReadRefused(RuntimeError):
    """The satellite refused the read (outside its folders, not a file...): its words."""


class ReadFailed(RuntimeError):
    """No usable answer: too slow, the link dropped, or an answer that can't be read."""


class ReadTimedOut(ReadFailed):
    """The satellite didn't answer in time."""


def _messages(exc: BaseException) -> list[str]:
    """``exc``'s message and those of what it wraps (a task group's, a cause)."""
    found = [str(exc)]
    for inner in (*getattr(exc, "exceptions", ()), exc.__cause__):
        if isinstance(inner, BaseException):
            found.extend(_messages(inner))
    return found


def _error_text(result: Any) -> str:
    text = "".join(getattr(part, "text", "") for part in result.content or ())
    return text.strip() or "The satellite refused this read."


async def _ask(name: str, tool: str, arguments: dict[str, Any]) -> Any:
    async with satellite_session(name) as session:
        await session.initialize()
        result = await session.call_tool(tool, arguments)
    # Raised outside the session: inside, its task group would wrap it.
    if result.is_error:
        raise ReadRefused(_error_text(result))
    return result.structured_content


async def read(
    name: str, tool: str, arguments: dict[str, Any] | None = None, timeout: float = TIMEOUT_SECONDS
) -> Any:
    """The structured answer of read-only ``tool`` on satellite ``name``.

    Raises ``SatelliteOffline``, ``ReadRefused`` or ``ReadFailed``.
    """
    if tool not in READ_ONLY_TOOLS:
        raise ValueError(f"{tool!r} is not one of the satellite's read-only tools.")
    task = asyncio.create_task(_ask(name, tool, arguments or {}))
    try:
        done, _pending = await asyncio.wait({task}, timeout=timeout)
    except asyncio.CancelledError:
        task.cancel()  # the page went away: its read needn't hold a session
        raise
    if not done:
        task.cancel()
        raise ReadTimedOut("The satellite didn't answer in time; try again.")
    if task.cancelled():
        raise SatelliteOffline(name)  # its link dropped: the hub ended the read
    exc = task.exception()
    if isinstance(exc, (SatelliteOffline, ReadRefused)):
        raise exc
    if exc is not None:
        logger.info("Reading %s from satellite %s failed: %s", tool, name, exc)
        if any("too large for the satellite link" in m.lower() for m in _messages(exc)):
            # A retry gets the same: say what helps instead.
            raise ReadFailed(
                "Too large for the satellite link: lower the satellite's max_read_bytes, "
                "or open the file on the laptop."
            ) from exc
        raise ReadFailed("The satellite's answer was lost; try again.") from exc
    return task.result()

"""A tool call to a satellite: never run twice (ADR-0003, decision 4).

The general MCP path retries a call once on a fresh session after a transport
failure. A satellite's command may already have run when its connection
dropped, so a call sent to one either returns, or fails as "offline" (nothing
was sent) or "outcome unknown" (it was sent, its result was lost).

A satellite that keeps a journal (``replay`` in its ``hello``, #703 v3e) turns
most "outcome unknown" into the real outcome: each call carries an id, and
after a drop the gateway waits for the same satellite process (its
``boot_id``) to come back, then sends the call again with that id once. The
satellite answers it from its journal: the result it kept, or the call still
running, or, if the first send never reached it, a first run.
"""

from __future__ import annotations

import logging
import secrets
from typing import TYPE_CHECKING, Any

from precursor.backend.services.mcp.failures import _find_in_exception, is_transport_failure
from precursor.backend.services.satellites.hub import (
    SatelliteCallLost,
    SatelliteLink,
    SatelliteOffline,
    get_hub,
)

if TYPE_CHECKING:
    from precursor.backend.services.mcp.client import ActiveTools

logger = logging.getLogger(__name__)

CALL_ID_KEY = "precursor/call_id"  # read by ``satellite_node.journal``
REPLAY_WAIT_SECONDS = 60.0


def _lost(exc: BaseException) -> bool:
    if is_transport_failure(exc) or _find_in_exception(exc, ConnectionError) is not None:
        return True
    return "connection closed" in str(exc).lower()


async def _call(worker: Any, raw_name: str, args: dict[str, Any], meta: Any) -> Any:
    # ``meta`` only with an id: a call to a satellite without a journal stays as it was.
    return await worker.call(raw_name, args, **({"meta": meta} if meta is not None else {}))


async def _drop_session(tools: ActiveTools, server: str, worker: Any) -> None:
    """The session of the lost call went with its link (it may still look alive
    while it tears down): never reused, the next send opens one on the new link."""
    if tools.workers.get(server) is worker:
        tools.workers.pop(server, None)
    await tools.manager.recycle_worker(server, worker)


async def _replay(
    tools: ActiveTools, back: SatelliteLink, raw_name: str, args: dict[str, Any], meta: Any
) -> Any:
    """Send the call once more, on a session of ``back`` only: the process whose
    journal knows it. Anything else, or another drop, is "outcome unknown"."""
    hub, server = get_hub(), back.name
    try:
        worker = await tools.ensure_server(server)
    except Exception as exc:
        raise SatelliteCallLost(server) from exc  # it may have run: never "try again"
    if hub.link(server) is not back:
        raise SatelliteCallLost(server)  # another process now: its journal is empty
    try:
        return await _call(worker, raw_name, args, meta)
    except Exception as exc:
        if hub.link(server) is not back or _lost(exc):
            raise SatelliteCallLost(server) from exc  # sent once more, never a third time
        raise


async def _back(link: SatelliteLink) -> SatelliteLink | None:
    """The same satellite process connected again, or ``None`` (it restarted, or
    didn't come back in time): only it can answer from its journal."""
    back = await get_hub().next_link(link.name, link, REPLAY_WAIT_SECONDS)
    if back is None or not back.replay or back.boot_id != link.boot_id:
        return None
    return back


async def call_satellite(
    tools: ActiveTools, server: str, raw_name: str, args: dict[str, Any]
) -> Any:
    hub = get_hub()
    link = hub.link(server)
    if link is None:
        raise SatelliteOffline(server)
    meta = {CALL_ID_KEY: secrets.token_hex(16)} if link.replay and link.boot_id else None
    # Outside the try: failing to open a session sent nothing, so it isn't a lost call.
    worker = await tools.ensure_server(server)
    try:
        return await _call(worker, raw_name, args, meta)
    except Exception as exc:
        if hub.link(server) is link and not _lost(exc):
            raise
        lost: Exception = exc
    back = await _back(link) if meta is not None else None
    if back is None:
        raise SatelliteCallLost(server) from lost
    await _drop_session(tools, server, worker)
    logger.info("Satellite %s is back: asking for %s again by its id.", server, raw_name)
    return await _replay(tools, back, raw_name, args, meta)

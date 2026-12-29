"""A tool call to a satellite: never replayed (ADR-0003, decision 4).

The general MCP path retries a call once on a fresh session after a transport
failure. A satellite's command may already have run when its connection
dropped, so a call sent to one either returns, or fails as "offline" (nothing
was sent) or "outcome unknown" (it was sent, its result was lost).
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from precursor.backend.services.mcp.failures import _find_in_exception, is_transport_failure
from precursor.backend.services.satellites.hub import (
    SatelliteCallLost,
    SatelliteOffline,
    get_hub,
)

if TYPE_CHECKING:
    from precursor.backend.services.mcp.client import ActiveTools


def _lost(exc: BaseException) -> bool:
    if is_transport_failure(exc) or _find_in_exception(exc, ConnectionError) is not None:
        return True
    return "connection closed" in str(exc).lower()


async def call_satellite(
    tools: ActiveTools, server: str, raw_name: str, args: dict[str, Any]
) -> Any:
    hub = get_hub()
    link = hub.link(server)
    if link is None:
        raise SatelliteOffline(server)
    worker = await tools.ensure_server(server)
    try:
        return await worker.call(raw_name, args)
    except Exception as exc:
        if hub.link(server) is not link or _lost(exc):
            raise SatelliteCallLost(server) from exc
        raise

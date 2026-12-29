"""The MCP server entries of paired satellites, kept in step with their sessions."""

from __future__ import annotations

import logging

from precursor.backend.services.mcp.client import get_mcp_client_manager
from precursor.backend.services.remote_access import sessions as store
from precursor.backend.services.satellites.frames import REVOKED_CLOSE_CODE
from precursor.backend.services.satellites.hub import get_hub

logger = logging.getLogger(__name__)


async def sync_entries() -> None:
    """Register an entry per paired satellite; drop the ones no longer paired.

    A dropped satellite's live connection is closed with it.
    """
    from precursor.backend.db import SessionLocal

    async with SessionLocal() as db:
        state = await store.load(db)
    paired = set(store.satellite_names(state))
    manager = get_mcp_client_manager()
    for name in sorted(paired):
        try:
            manager.register_satellite_entry(name)
        except ValueError as exc:
            logger.warning("Satellite %s has no tools: %s", name, exc)
    hub = get_hub()
    for name in manager.satellite_names() - paired:
        manager.unregister_satellite_entry(name)
    for link in hub.links():
        if link.name not in paired:
            await link.close(REVOKED_CLOSE_CODE, "signed out")


def mark_online(name: str) -> None:
    """A satellite just connected: let the next turn connect to it at once.

    Its failed connects while it was away put it in backoff; that was about
    its absence, not about it.
    """
    entry = get_mcp_client_manager().get(name)
    if entry is None:
        return
    entry.backoff.clear()
    entry.state = "disconnected"
    entry.error = None


def mark_offline(name: str) -> None:
    """Its link closed: Settings shows it offline, not as a server still ready."""
    entry = get_mcp_client_manager().get(name)
    if entry is None:
        return
    entry.state = "disconnected"
    entry.error = f"Satellite '{name}' is offline."


async def enable(name: str) -> None:
    """Switch a newly paired satellite's tools on, like a server the user enabled."""
    from precursor.backend.db import SessionLocal
    from precursor.backend.services.app_settings import resolve_mcp_enabled
    from precursor.backend.services.setting_rows import store_setting

    async with SessionLocal() as db:
        enabled = await resolve_mcp_enabled(db)
        if enabled.get(name):
            return
        await store_setting(db, "mcp_enabled", {**enabled, name: True})
        await db.commit()

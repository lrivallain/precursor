"""The user's tool servers, described for a plugin that delegates to them.

A plugin can't call the tools itself (``ask_assistant`` runs a turn that
does), but it can tell its own model what they are good for, so the model
knows when to delegate.
"""

from __future__ import annotations

from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.services.app_settings import resolve_mcp_enabled
from precursor.backend.services.mcp.client import get_mcp_client_manager


@dataclass(frozen=True)
class ToolInfo:
    name: str
    description: str


@dataclass(frozen=True)
class ToolServer:
    name: str
    tools: list[ToolInfo]


def _first_line(text: str | None) -> str:
    return (text or "").strip().split("\n", 1)[0][:200]


async def tool_servers(session: AsyncSession) -> list[ToolServer]:
    """The enabled servers whose tools are known (connected, or listed from cache)."""
    enabled = await resolve_mcp_enabled(session)
    servers: list[ToolServer] = []
    for entry in get_mcp_client_manager().list_entries():
        if not enabled.get(entry.name) or not entry.tools or entry.state == "error":
            continue
        tools = [ToolInfo(t.name, _first_line(t.description)) for t in entry.tools]
        servers.append(ToolServer(entry.name, tools))
    return servers

"""The user's tool servers, described for a plugin that delegates to them,
and read directly when a model turn isn't worth it.

``ask_assistant`` runs a turn that uses the tools; ``tool_servers`` tells the
plugin's own model what they are good for, so it knows when to delegate. For
data a plugin reads again and again (the agenda, unread mails), ``call_tool``
runs one read-only tool of an enabled server, with no model involved.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

import anyio
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.services import approvals
from precursor.backend.services.app_settings import resolve_mcp_enabled
from precursor.backend.services.mcp.client import get_mcp_client_manager
from precursor.backend.services.plugin_conversations import PluginConversationError
from precursor.backend.services.turn_engine import format_tool_result
from precursor.backend.services.workspaces import WORKSPACE_READ_TOOLS, WORKSPACE_WRITE_TOOLS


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


#: What ``ask_assistant``'s headless turn keeps of Precursor's own server
#: (``turn._headless_precursor_tools``): the workspace file tools only.
_PRECURSOR_SERVER = "precursor"
_HEADLESS_PRECURSOR_TOOLS = WORKSPACE_READ_TOOLS | WORKSPACE_WRITE_TOOLS


async def tool_servers(session: AsyncSession) -> list[ToolServer]:
    """The enabled servers whose tools are known (connected, or listed from cache),
    with the tools an ``ask_assistant`` turn can actually call."""
    enabled = await resolve_mcp_enabled(session)
    servers: list[ToolServer] = []
    for entry in get_mcp_client_manager().list_entries():
        if not enabled.get(entry.name) or not entry.tools or entry.state == "error":
            continue
        tools = [
            ToolInfo(t.name, _first_line(t.description))
            for t in entry.tools
            if entry.name != _PRECURSOR_SERVER or t.name in _HEADLESS_PRECURSOR_TOOLS
        ]
        if tools:
            servers.append(ToolServer(entry.name, tools))
    return servers


async def call_tool(
    session: AsyncSession,
    chat_id: int,
    server: str,
    tool: str,
    arguments: dict[str, Any] | None = None,
    *,
    timeout: float = 30,
) -> str:
    """Run one read-only tool of an enabled server and return its text result.

    No model is involved. Refused with ``PluginConversationError``: a server
    that isn't enabled (or is Precursor's own: use ``plugin_api``), an unknown
    tool, a tool that may change data, a call the approval rules of the
    plugin's chat ``chat_id`` would hold for the user, a server that can't be
    reached (a broken one is skipped at once, #644), an error result, or no
    result within ``timeout`` seconds.
    """
    enabled = await resolve_mcp_enabled(session)
    if server == _PRECURSOR_SERVER or not enabled.get(server):
        raise PluginConversationError(f"Tool server {server!r} is not enabled.")
    manager = get_mcp_client_manager()
    entry = manager.get(server)
    found = next((t for t in (entry.tools if entry else None) or [] if t.name == tool), None)
    if found is None:
        raise PluginConversationError(f"{server!r} has no tool {tool!r}.")
    if not approvals.is_read_only(server, tool, found):
        raise PluginConversationError(
            f"{server}.{tool} may change data: only read-only tools run here."
        )
    args = arguments or {}
    gate = await approvals.build_gate(session, "chat", chat_id)
    why = gate.reason_for(found.qualified_name, server, tool, found, json.dumps(args))
    if why is not None:
        raise PluginConversationError(why)
    try:
        with anyio.fail_after(timeout):
            async with manager.acquired([server], advertise_cached=True) as active:
                down = dict(active.unavailable)
                if server in down:
                    raise PluginConversationError(f"{server!r} is unavailable: {down[server]}")
                result = await active.call_tool(server, tool, args)
    except TimeoutError as exc:
        raise PluginConversationError(f"{server}.{tool} gave no result in time.") from exc
    text = format_tool_result(result)
    if getattr(result, "is_error", False) or getattr(result, "isError", False):
        raise PluginConversationError(f"{server}.{tool} failed: {text[:500]}")
    return text

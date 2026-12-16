"""The user's tool servers, described for a plugin that delegates to them,
and read directly when a model turn isn't worth it.

``ask_assistant`` runs a turn that uses the tools; ``tool_servers`` tells the
plugin's own model what they are good for, so it knows when to delegate. For
data a plugin reads again and again (the agenda, unread mails), ``call_tool``
runs one read-only tool of an enabled server, with no model involved.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

import anyio
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.services import approvals
from precursor.backend.services.app_settings import resolve_mcp_enabled
from precursor.backend.services.github_auth import resolve_github_token
from precursor.backend.services.mcp.client import get_mcp_client_manager
from precursor.backend.services.plugin_targets import (
    Conversation,
    PluginConversationError,
    chat_id_alias,
    load_target,
    target_of,
)
from precursor.backend.services.turn_engine import format_tool_result
from precursor.backend.services.workspaces import CANVAS_WRITE_TOOLS, HEADLESS_PRECURSOR_TOOLS

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolInfo:
    name: str
    description: str
    #: Whether ``call_tool`` may run it (it can't change anything).
    read_only: bool = False
    #: Its arguments, as the server describes them (JSON Schema).
    input_schema: dict[str, Any] = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class ToolServer:
    name: str
    tools: list[ToolInfo]


def _first_line(text: str | None) -> str:
    return (text or "").strip().split("\n", 1)[0][:200]


_PRECURSOR_SERVER = "precursor"


def _reads_only(server: str, tool: Any) -> bool:
    """Whether a listed tool can't change anything. The canvas writes run without
    asking under the balanced policy (``approvals.is_read_only``), but they do write."""
    if server == _PRECURSOR_SERVER and tool.name in CANVAS_WRITE_TOOLS:
        return False
    return approvals.is_read_only(server, tool.name, tool)


async def tool_servers(session: AsyncSession) -> list[ToolServer]:
    """The enabled servers whose tools are known (connected, or listed from cache),
    with the tools an ``ask_assistant`` turn can actually call."""
    enabled = await resolve_mcp_enabled(session)
    servers: list[ToolServer] = []
    for entry in get_mcp_client_manager().list_entries():
        if not enabled.get(entry.name) or not entry.tools or entry.state == "error":
            continue
        tools = [
            ToolInfo(
                t.name,
                _first_line(t.description),
                read_only=_reads_only(entry.name, t),
                input_schema=getattr(t, "input_schema", None) or {},
            )
            for t in entry.tools
            # Of Precursor's own server, what ``ask_assistant``'s headless turn keeps.
            if entry.name != _PRECURSOR_SERVER or t.name in HEADLESS_PRECURSOR_TOOLS
        ]
        if tools:
            servers.append(ToolServer(entry.name, tools))
    return servers


@chat_id_alias
async def call_tool(
    session: AsyncSession,
    conversation: Conversation,
    server: str,
    tool: str,
    arguments: dict[str, Any] | None = None,
    *,
    timeout: float = 30,
) -> str:
    """Run one read-only tool of an enabled server and return its text result.

    No model is involved. Refused with ``PluginConversationError``: a server
    that isn't enabled (or is Precursor's own: use ``plugin_api``), an unknown
    tool, a tool that may change data, a call the approval rules of
    ``conversation`` would hold for the user, an unknown conversation (or an
    agent), a server that can't be reached (a broken one is skipped at once,
    #644), an error result, or no result within ``timeout`` seconds.

    ``conversation`` is the topic or chat the call is made for (the one a voice
    session is held in, say), or a chat by its id: its policy and its allow and
    ask rules decide, as they would for a tool call of its own turn.
    """
    enabled = await resolve_mcp_enabled(session)
    if server == _PRECURSOR_SERVER or not enabled.get(server):
        raise PluginConversationError(f"Tool server {server!r} is not enabled.")
    args = arguments or {}
    try:
        encoded = json.dumps(args)
    except (TypeError, ValueError) as exc:
        raise PluginConversationError(f"Arguments for {server}.{tool} aren't JSON: {exc}") from exc
    await load_target(session, conversation)
    kind, container_id = target_of(conversation)
    gate = await approvals.build_gate(session, kind, container_id)
    # The turn's own token: without it the GitHub server's warm worker would be
    # retired for an unauthenticated one.
    token = await resolve_github_token(session)
    manager = get_mcp_client_manager()
    try:
        with anyio.fail_after(timeout):
            async with manager.acquired([server], github_token=token) as active:
                down = dict(active.unavailable)
                if server in down:
                    raise PluginConversationError(f"{server!r} is unavailable: {down[server]}")
                # The connected server's own catalogue, not the cached one: a tool
                # it no longer offers, or now marks as mutating, is refused.
                found = _connected_tool(active.tools, server, tool)
                _check(gate, found, server, tool, encoded)
                logger.info("Plugin tool call: %s.%s (%s %s)", server, tool, kind, container_id)
                result = await active.call_tool(server, tool, args)
    except PluginConversationError:
        raise
    except TimeoutError as exc:
        raise PluginConversationError(f"{server}.{tool} gave no result in time.") from exc
    except Exception as exc:  # a dead worker, a sign-in needed, the transport
        raise PluginConversationError(f"{server}.{tool} could not run: {exc}") from exc
    text = format_tool_result(result)
    if getattr(result, "is_error", False) or getattr(result, "isError", False):
        raise PluginConversationError(f"{server}.{tool} failed: {text[:500]}")
    return text


def _connected_tool(tools: list[Any], server: str, tool: str) -> Any:
    found = next((t for t in tools if t.server == server and t.name == tool), None)
    if found is None:
        raise PluginConversationError(f"{server!r} has no tool {tool!r}.")
    return found


def _check(gate: approvals.ApprovalGate, found: Any, server: str, tool: str, encoded: str) -> None:
    """Refuse a call that may change data, or that the conversation's rules would hold."""
    if not approvals.is_read_only(server, tool, found):
        raise PluginConversationError(
            f"{server}.{tool} may change data: only read-only tools run here."
        )
    why = gate.reason_for(found.qualified_name, server, tool, found, encoded)
    if why is not None:
        raise PluginConversationError(why)

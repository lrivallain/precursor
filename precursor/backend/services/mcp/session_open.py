"""Open an MCP client session over an entry's transport.

One branch per transport, so the client manager only adopts the session's
tools, whatever carries it. ``started_session`` also starts it, in the protocol
revision its server is best served by (``negotiation.py``).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Literal

from mcp import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client

from precursor.backend.services.mcp import negotiation
from precursor.backend.services.mcp.elicitation import session_kwargs
from precursor.backend.services.mcp.transport import streamable_http_session
from precursor.backend.services.work_dirs import stdio_cwd

if TYPE_CHECKING:
    from precursor.backend.services.mcp.client import MCPServerEntry

# What a user or a plugin may configure.
ExternalTransport = Literal["streamable_http", "stdio"]
# Every transport an entry may have: satellites are registered by the gateway.
MCPTransport = Literal["streamable_http", "stdio", "satellite"]


def _http_headers(entry: MCPServerEntry, github_token: str) -> dict[str, str] | None:
    if not entry.url:
        from precursor.backend.services.mcp.agent365 import (
            TENANT_REQUIRED_MESSAGE,
            is_agent365_server,
        )

        raise RuntimeError(
            TENANT_REQUIRED_MESSAGE
            if is_agent365_server(entry.name)
            else f"MCP server '{entry.name}' has no URL configured"
        )
    headers = entry.headers_provider(github_token) if entry.headers_provider else None
    if entry.headers_provider and headers is None and entry.auth_provider is None:
        raise RuntimeError(
            f"MCP server '{entry.name}' has no credentials; configure them in Settings"
        )
    return headers


@asynccontextmanager
async def transport_session(
    entry: MCPServerEntry, *, github_token: str = ""
) -> AsyncIterator[ClientSession]:
    """An uninitialized session for ``entry``, closed with the context."""
    if entry.transport == "streamable_http":
        headers = _http_headers(entry, github_token)
        assert entry.url is not None  # checked by _http_headers
        async with streamable_http_session(
            entry.url, headers=headers, auth=entry.auth_provider, **session_kwargs(entry.name)
        ) as session:
            yield session
    elif entry.transport == "stdio":
        if not entry.command:
            raise RuntimeError(f"MCP server '{entry.name}' has no command configured")
        params = StdioServerParameters(
            command=entry.command,
            args=list(entry.args),
            env=entry.env,
            cwd=stdio_cwd(entry.name, entry.builtin, entry.command, entry.args),
        )
        async with (
            stdio_client(params) as (read, write),
            ClientSession(read, write, **session_kwargs(entry.name)) as session,
        ):
            yield session
    elif entry.transport == "satellite":
        from precursor.backend.services.satellites.hub import satellite_session

        async with satellite_session(entry.name) as session:
            yield session
    else:
        raise RuntimeError(
            f"MCP server '{entry.name}' has unsupported transport {entry.transport!r}"
        )


@asynccontextmanager
async def started_session(
    entry: MCPServerEntry, *, github_token: str = ""
) -> AsyncIterator[ClientSession]:
    """A session for ``entry``, started (handshake or stateless revision), closed with the context."""
    async with transport_session(entry, github_token=github_token) as session:
        await negotiation.connect(session, entry)
        yield session

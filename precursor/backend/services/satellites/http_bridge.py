"""An HTTP MCP server on stdio, on the gateway, for an agent on a satellite (#703, v3d).

An agent that runs on a satellite reaches its MCP servers through the
satellite's pipe, and the gateway runs each one as a command (``open_pipe``).
For a server the gateway reaches over HTTP (``github``, an OAuth server,
another satellite's relay on loopback), that command is this module: it
carries the stdio messages to the server and back. The server's URL and
headers (a GitHub token, an OAuth bearer) are in this process's environment,
on the gateway: they never reach the satellite.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from typing import Any

import anyio

ENV_URL = "PRECURSOR_BRIDGE_URL"
ENV_HEADERS = "PRECURSOR_BRIDGE_HEADERS"
MODULE = "precursor.backend.services.satellites.http_bridge"

logger = logging.getLogger(__name__)


def command(url: str, headers: dict[str, str]) -> tuple[list[str], dict[str, str]]:
    """The argv and environment that serve ``url`` on stdio."""
    env = {**os.environ, ENV_URL: url, ENV_HEADERS: json.dumps(headers)}
    return [sys.executable, "-m", MODULE], env


async def _pump(source: Any, sink: Any, done: anyio.CancelScope) -> None:
    async for message in source:
        if isinstance(message, Exception):
            logger.warning("MCP bridge: %s", message)
            continue
        await sink.send(message)
    done.cancel()  # either side closed: the bridge is over


async def bridge(url: str, headers: dict[str, str]) -> None:
    import httpx2
    from mcp.client.streamable_http import streamable_http_client
    from mcp.server.stdio import stdio_server

    # The app's own transport settings: its timeouts, and its SSE event cap (a
    # large tool result is one event; mcp 2.2 gets the cap patched in on import).
    from precursor.backend.services.mcp import transport

    async with (
        httpx2.AsyncClient(headers=headers, timeout=transport.http_timeout()) as http,
        streamable_http_client(url, http_client=http, **transport.sse_cap()) as (
            server_read,
            server_write,
        ),
        stdio_server() as (agent_read, agent_write),
        anyio.create_task_group() as tasks,
    ):
        tasks.start_soon(_pump, agent_read, server_write, tasks.cancel_scope)
        tasks.start_soon(_pump, server_read, agent_write, tasks.cancel_scope)


def main() -> None:
    logging.basicConfig(level=logging.WARNING, stream=sys.stderr)
    url = os.environ.get(ENV_URL)
    if not url:
        sys.exit(f"{ENV_URL} is not set.")
    headers = json.loads(os.environ.get(ENV_HEADERS) or "{}")
    anyio.run(bridge, url, {str(k): str(v) for k, v in headers.items()})


if __name__ == "__main__":
    main()

"""Precursor's own MCP server takes its calls side by side (#587).

Its ``post_message`` waits for a turn in the app, and that turn's workspace
tool calls come back through the same warm worker: served one at a time, the
two would wait on each other until the turn timed out.
"""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any

from precursor.backend.services.mcp.client import MCPClientManager, MCPToolDef


class _Session:
    """A session whose ``post_message`` only returns once a nested call went through."""

    def __init__(self, manager: MCPClientManager, server: str) -> None:
        self.manager, self.server = manager, server
        self.order: list[str] = []

    async def call_tool(self, name: str, args: dict[str, Any]) -> str:
        self.order.append(f"start {name}")
        if name == "post_message":
            # The posted turn reads a workspace file through the same server.
            active = await self.manager.acquire([self.server])
            await active.call_tool(self.server, "read_workspace_file", {})
        else:
            await asyncio.sleep(0.01)
        self.order.append(f"end {name}")
        return name


def _manager(server: str) -> tuple[MCPClientManager, _Session]:
    manager = MCPClientManager()
    session = _Session(manager, server)

    @asynccontextmanager
    async def fake_open(name: str, *, github_token: str = "") -> Any:
        tools = [
            MCPToolDef(server=name, name=tool, description="", input_schema={"type": "object"})
            for tool in ("post_message", "read_workspace_file", "ping")
        ]
        yield session, tools

    manager._open_transport = fake_open  # type: ignore[method-assign]
    return manager, session


async def test_a_nested_call_to_precursor_does_not_wait_behind_its_caller() -> None:
    manager, session = _manager("precursor")
    try:
        active = await manager.acquire(["precursor"])
        reply = await asyncio.wait_for(active.call_tool("precursor", "post_message", {}), 5)
        assert reply == "post_message"
        assert session.order == [
            "start post_message",
            "start read_workspace_file",
            "end read_workspace_file",
            "end post_message",
        ]
    finally:
        await manager.aclose()


async def test_other_servers_still_take_one_call_at_a_time() -> None:
    manager, session = _manager("alpha")
    try:
        active = await manager.acquire(["alpha"])
        await asyncio.gather(
            active.call_tool("alpha", "ping", {}), active.call_tool("alpha", "ping", {})
        )
        assert session.order == ["start ping", "end ping", "start ping", "end ping"]
    finally:
        await manager.aclose()


async def test_closing_the_worker_ends_the_calls_in_flight() -> None:
    manager, session = _manager("precursor")
    hold = asyncio.Event()

    async def held(name: str, args: dict[str, Any]) -> str:
        session.order.append(f"start {name}")
        await hold.wait()  # a post_message whose turn never ends
        return name

    session.call_tool = held  # type: ignore[method-assign]
    active = await manager.acquire(["precursor"])
    call = asyncio.create_task(active.call_tool("precursor", "post_message", {}))
    while not session.order:
        await asyncio.sleep(0)
    await asyncio.wait_for(manager.aclose(), 5)  # e.g. a settings change retires it
    # Its caller isn't left waiting on the closed session: the call fails as a
    # closed session does, and so runs again on a fresh one.
    while len(session.order) < 2:
        await asyncio.sleep(0.01)
    hold.set()
    assert await asyncio.wait_for(call, 5) == "post_message"
    await manager.aclose()

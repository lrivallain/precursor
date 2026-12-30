"""The warm session of one MCP server, owned by a task of its own.

``MCPClientManager`` (``client.py``) keeps one per server and reaches it by
queueing calls: the session must be opened and closed in the same task.
"""

from __future__ import annotations

import asyncio
import contextlib
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import anyio

from precursor.backend.config import get_settings
from precursor.backend.services.mcp import elicitation

if TYPE_CHECKING:
    from mcp import ClientSession

    from precursor.backend.services.mcp.client import MCPClientManager, MCPToolDef


@dataclass(slots=True)
class _ToolCall:
    raw_name: str
    args: dict[str, Any]
    future: asyncio.Future[Any]
    # The caller's call, so a server's question during it finds its conversation.
    scope: elicitation.CallScope | None = None


@dataclass(slots=True)
class _ListTools:
    """Ask the worker's session to re-list its tools (cache refresh)."""

    future: asyncio.Future[list[MCPToolDef]]


_WorkerItem = _ToolCall | _ListTools


class ServerWorker:
    """Owns a long-lived MCP session inside a dedicated task.

    The session is opened *and* closed in the same task (an anyio requirement —
    the SDK's transports bind cancel scopes to their owning task), so callers on
    other tasks reach it only by enqueueing tool calls. The session is held warm
    until idle for ``mcp_idle_ttl_seconds`` or until :meth:`aclose`.
    """

    def __init__(self, manager: MCPClientManager, name: str, github_token: str) -> None:
        self._manager = manager
        self.name = name
        self.github_token = github_token
        self._queue: asyncio.Queue[_WorkerItem | None] = asyncio.Queue()
        self._ready: asyncio.Future[list[MCPToolDef]] = asyncio.get_running_loop().create_future()
        self._serving = 0  # calls in flight
        self._task = asyncio.create_task(self._run())

    @property
    def alive(self) -> bool:
        return not self._task.done()

    @property
    def connected(self) -> bool:
        """Whether the session is up: started, initialized, and still running."""
        ready = self._ready
        return self.alive and ready.done() and not ready.cancelled() and ready.exception() is None

    async def wait_ready(self) -> list[MCPToolDef]:
        """Block until the session has initialized; returns its tools or raises."""
        return await self._ready

    def unawaited(self) -> ServerWorker:
        """Mark a connect nobody waits on (a background retry).

        Its failure is already recorded on the entry; retrieving it here keeps
        asyncio from logging "Future exception was never retrieved".
        """
        self._ready.add_done_callback(lambda ready: ready.cancelled() or ready.exception())
        return self

    async def call(self, raw_name: str, args: dict[str, Any]) -> Any:
        if self._task.done():
            raise RuntimeError(f"MCP server '{self.name}' session is not running")
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        scope = elicitation.current_scope()
        await self._queue.put(_ToolCall(raw_name=raw_name, args=args, future=future, scope=scope))
        return await future

    async def list_tools(self) -> list[MCPToolDef]:
        """Re-list the live session's tools (runs inside the session's own task)."""
        if self._task.done():
            raise RuntimeError(f"MCP server '{self.name}' session is not running")
        future: asyncio.Future[list[MCPToolDef]] = asyncio.get_running_loop().create_future()
        await self._queue.put(_ListTools(future=future))
        return await future

    async def aclose(self) -> None:
        if self._task.done():
            return
        await self._queue.put(None)  # graceful-shutdown sentinel
        try:
            await asyncio.wait_for(asyncio.shield(self._task), timeout=10)
        except (TimeoutError, asyncio.CancelledError):
            self._task.cancel()
            with contextlib.suppress(BaseException):
                await self._task

    async def _run(self) -> None:
        idle_ttl = get_settings().mcp_idle_ttl_seconds
        timeout = idle_ttl if idle_ttl > 0 else None
        # Precursor's own server takes its calls side by side: its post_message
        # waits for a turn whose workspace tool calls come back through this worker.
        # So does a satellite: several agents and chats share one, and a long
        # command must not hold up every other call to that machine (#703).
        concurrent = self.name == "precursor" or self._manager.is_satellite(self.name)
        elicitation.detach()  # this task serves every conversation, not the call that started it
        try:
            async with (
                self._manager._open_transport(self.name, github_token=self.github_token) as (
                    session,
                    tools,
                ),
                anyio.create_task_group() as calls,
            ):
                if not self._ready.done():
                    self._ready.set_result(tools)
                while True:
                    try:
                        item = await asyncio.wait_for(self._queue.get(), timeout=timeout)
                    except TimeoutError:
                        if self._serving:
                            continue  # a call still runs: not idle
                        break  # idle → release the warm session
                    if item is None:
                        calls.cancel_scope.cancel()  # closing: the calls in flight end now
                        break  # shutdown sentinel
                    if item.future.done():
                        continue  # caller already gave up
                    if concurrent:
                        calls.start_soon(self._serve, session, item)
                    else:
                        await self._serve(session, item)
        except BaseException as exc:
            if not self._ready.done():
                self._ready.set_exception(exc)
        finally:
            self._fail_pending(RuntimeError(f"MCP server '{self.name}' session closed"))

    async def _serve(self, session: ClientSession, item: _WorkerItem) -> None:
        """Run one queued call in the session's task; its outcome goes to its future."""
        self._serving += 1
        try:
            if isinstance(item, _ListTools):
                result: Any = await self._manager._fetch_tools(self.name, session)
            else:
                with elicitation.serving(self.name, item.scope):
                    result = await session.call_tool(item.raw_name, item.args)
        except Exception as exc:
            if not item.future.done():
                item.future.set_exception(exc)
        else:
            if not item.future.done():
                item.future.set_result(result)
        finally:
            self._serving -= 1
            if not item.future.done():  # cut short: the worker closes
                item.future.set_exception(RuntimeError(f"MCP server '{self.name}' session closed"))

    def _fail_pending(self, exc: Exception) -> None:
        """Reject any still-queued calls so callers don't hang after teardown."""
        while True:
            try:
                item = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if item is not None and not item.future.done():
                item.future.set_exception(exc)

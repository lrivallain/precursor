"""The warm session of one MCP server, owned by a task of its own.

``MCPClientManager`` (``client.py``) keeps one per server and reaches it by
queueing calls: the session must be opened and closed in the same task.

Every conversation shares a server's session, so how its calls run matters
(#735): side by side for Precursor's own server and satellites; side by side up
to ``mcp_http_max_concurrent_calls`` over streamable HTTP, where each call is a
request of its own; one at a time over stdio, where a server's question is
matched to the one call in flight (``services/mcp/elicitation.py``).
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
    # The request's ``_meta`` (a satellite call's id, #703 v3e).
    meta: Any = None


@dataclass(slots=True)
class _ListTools:
    """Ask the worker's session to re-list its tools (cache refresh)."""

    future: asyncio.Future[list[MCPToolDef]]


_WorkerItem = _ToolCall | _ListTools

# Calls side by side on one HTTP session, whatever the setting.
MAX_HTTP_CALLS = 16


class _Drain:
    """Queue marker: take nothing new, let the calls in flight end, then close."""


# Workers draining in the background: nothing else may hold them (asyncio keeps
# only weak references to running tasks), and shutdown closes them.
_DRAINING: set[ServerWorker] = set()


def draining_workers() -> list[ServerWorker]:
    return list(_DRAINING)


def _closed(name: str) -> RuntimeError:
    # "session closed" is a transport failure: the caller retries on a fresh worker.
    return RuntimeError(f"MCP server '{name}' session closed")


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
        self._queue: asyncio.Queue[_WorkerItem | _Drain | None] = asyncio.Queue()
        self._ready: asyncio.Future[list[MCPToolDef]] = asyncio.get_running_loop().create_future()
        self._serving = 0  # calls in flight, or waiting for a free slot
        self._draining = False
        # Calls waiting for a free slot (capped HTTP): a drain wakes them to fail.
        self._slot_waits: set[anyio.CancelScope] = set()
        # Calls cut short with their session: failed once the session's own end is
        # recorded (a sign-in it needs, say), so a retry sees why it ended.
        self._cut: list[_WorkerItem] = []
        self._task = asyncio.create_task(self._run())

    @property
    def alive(self) -> bool:
        """Whether it takes calls: running and not draining."""
        return not self._task.done() and not self._draining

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

    async def call(
        self, raw_name: str, args: dict[str, Any], meta: dict[str, Any] | None = None
    ) -> Any:
        if not self.alive:
            raise RuntimeError(f"MCP server '{self.name}' session is not running")
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        scope = elicitation.current_scope()
        await self._queue.put(
            _ToolCall(raw_name=raw_name, args=args, future=future, scope=scope, meta=meta)
        )
        return await future

    async def list_tools(self) -> list[MCPToolDef]:
        """Re-list the live session's tools (runs inside the session's own task)."""
        if not self.alive:
            raise RuntimeError(f"MCP server '{self.name}' session is not running")
        future: asyncio.Future[list[MCPToolDef]] = asyncio.get_running_loop().create_future()
        await self._queue.put(_ListTools(future=future))
        return await future

    def retire(self) -> None:
        """Stop taking calls; let those already sent end on this session, then close.

        For a session a call found dead (``MCPClientManager.recycle_worker``): the
        other calls on it may have reached the server, so they are neither cut
        nor replayed. Calls not yet sent (queued, or waiting for a slot) fail at
        once with "session closed", and their callers retry on a fresh worker.
        Returns at once; the drain runs on.
        """
        if self._task.done() or self._draining:
            return
        self._draining = True
        self._fail_pending(_closed(self.name))
        for wait in list(self._slot_waits):
            wait.cancel()
        self._queue.put_nowait(_Drain())
        _DRAINING.add(self)
        self._task.add_done_callback(lambda _task: _DRAINING.discard(self))

    async def aclose(self) -> None:
        if self._task.done():
            return
        if self._draining:
            # Its read loop is gone, so nothing would read the sentinel: end it now.
            self._task.cancel()
            with contextlib.suppress(BaseException):
                await self._task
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
        limit = self._call_limit()
        limiter = anyio.CapacityLimiter(limit) if limit is not None and limit > 1 else None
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
                    if isinstance(item, _Drain):
                        break  # leaving the task group waits for the calls in flight
                    if self._draining:
                        _fail(item, _closed(self.name))  # queued before the drain: not sent
                        continue
                    if item.future.done():
                        continue  # caller already gave up
                    if limit == 1:
                        await self._handle(session, item, None)
                    else:
                        calls.start_soon(self._handle, session, item, limiter)
        except BaseException as exc:
            if not self._ready.done():
                self._ready.set_exception(exc)
        finally:
            for item in self._cut:
                _fail(item, _closed(self.name))
            self._fail_pending(_closed(self.name))

    def _call_limit(self) -> int | None:
        """How many calls may run at once on this session (``None``: no limit)."""
        if self.name == "precursor" or self._manager.is_satellite(self.name):
            # Precursor's own server: its post_message waits for a turn whose
            # workspace calls come back through here. A satellite: a long command
            # mustn't hold up every other call to that machine (#703).
            return None
        entry = self._manager.get(self.name)
        if entry is not None and entry.transport == "streamable_http":
            return max(1, min(MAX_HTTP_CALLS, get_settings().mcp_http_max_concurrent_calls))
        return 1

    async def _handle(
        self, session: ClientSession, item: _WorkerItem, limiter: anyio.CapacityLimiter | None
    ) -> None:
        """Serve ``item`` once a slot is free (``limiter``), counted as busy meanwhile."""
        self._serving += 1
        try:
            if self._draining:
                return  # retired after it was scheduled, before it started: not sent
            if limiter is None:
                await self._serve(session, item)
            elif not await self._wait_for_slot(limiter):
                _fail(item, _closed(self.name))  # the session is going: not sent
            else:
                try:
                    if self._draining:
                        _fail(item, _closed(self.name))
                    elif not item.future.done():  # its caller may have given up meanwhile
                        await self._serve(session, item)
                finally:
                    limiter.release()
        finally:
            self._serving -= 1
            # However it ended (a close cancels a call waiting for its slot): never left pending.
            if item not in self._cut:
                _fail(item, _closed(self.name))

    async def _wait_for_slot(self, limiter: anyio.CapacityLimiter) -> bool:
        """Take a slot; ``False`` when a drain called the wait off."""
        with anyio.CancelScope() as wait:
            self._slot_waits.add(wait)
            try:
                await limiter.acquire()
                return True
            finally:
                self._slot_waits.discard(wait)
        return False

    async def _serve(self, session: ClientSession, item: _WorkerItem) -> None:
        """Run one queued call in the session's task; its outcome goes to its future."""
        try:
            if isinstance(item, _ListTools):
                result: Any = await self._manager._fetch_tools(self.name, session)
            else:
                with elicitation.serving(session, item.scope):
                    # ``meta`` only when there is one: a plain call stays as it was.
                    extra = {"meta": item.meta} if item.meta is not None else {}
                    result = await session.call_tool(item.raw_name, item.args, **extra)
        except Exception as exc:
            if not item.future.done():
                item.future.set_exception(exc)
        except BaseException:
            self._cut.append(item)  # cut short: the worker closes, and _run fails it
            raise
        else:
            if not item.future.done():
                item.future.set_result(result)

    def _fail_pending(self, exc: Exception) -> None:
        """Reject any still-queued calls so callers don't hang after teardown."""
        while True:
            try:
                item = self._queue.get_nowait()
            except asyncio.QueueEmpty:
                break
            if isinstance(item, _ToolCall | _ListTools):
                _fail(item, exc)


def _fail(item: _WorkerItem, exc: Exception) -> None:
    if not item.future.done():
        item.future.set_exception(exc)

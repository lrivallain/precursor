"""Which satellites are connected, and MCP sessions to them (gateway side)."""

from __future__ import annotations

import asyncio
import contextlib
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from mcp import ClientSession

from precursor.backend.clock import utcnow
from precursor.backend.services.loop_lock import LoopLock
from precursor.backend.services.satellites import frames
from precursor.backend.services.satellites.mux import ChannelClosed, McpMux
from precursor.backend.services.satellites.streams import CallMux, StreamMux


class SatelliteOffline(RuntimeError):
    """The satellite isn't connected: nothing was sent to it."""

    def __init__(self, name: str) -> None:
        super().__init__(
            f"Satellite '{name}' is offline: its machine is off, asleep or not connected "
            "to this gateway. Nothing was sent to it; try again once it is back. Outside a "
            f"workflow step, to wait for it, schedule a wakeup with satellite='{name}' and "
            "end your turn: you are woken up as soon as it reconnects."
        )


class SatelliteCallLost(RuntimeError):
    """The call reached the satellite, but its answer never came back."""

    def __init__(self, name: str) -> None:
        super().__init__(
            f"Outcome unknown: the call reached satellite '{name}', but the connection "
            "dropped before its result came back, so it may have run. Precursor does not "
            f"retry it: check on '{name}' before running it again."
        )


@dataclass(eq=False)
class SatelliteLink:
    """One satellite's live connection."""

    name: str
    session_id: str  # its remote access session
    send: Callable[[str], Awaitable[None]]
    close: Callable[[int, str], Awaitable[None]]
    version: str = ""
    # Its hello said a Copilot CLI is there for this gateway's agents (#703).
    agents_cli: bool = False
    # Its hello said a call sent again with its id is answered from its journal
    # (v3e), while the process ``boot_id`` names runs.
    replay: bool = False
    boot_id: str = ""
    connected_at: datetime = field(default_factory=utcnow)
    mux: McpMux = field(init=False)
    # Agents run on the satellite (#703, v3d): calls, and byte streams to its CLI
    # and from it to the MCP servers this gateway runs for them.
    calls: CallMux = field(init=False)
    streams: StreamMux = field(init=False)
    # The tasks holding an MCP session on this link (the MCP client's workers).
    holders: set[asyncio.Task[object]] = field(default_factory=set)
    _tasks: set[asyncio.Task[object]] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.mux = McpMux(self.send)
        self.calls = CallMux(self.send)
        self.streams = StreamMux(self.send)

    def spawn(self, work: Coroutine[Any, Any, object]) -> None:
        """Run ``work`` in the background for this link, kept until it ends."""
        task: asyncio.Task[object] = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def retire(self) -> None:
        """End every MCP session on this link, and the workers holding them.

        A worker whose link is gone still looks alive (it waits on its queue),
        so the next call would go to a dead session and read as lost. Ended
        now, the next call opens a session on the new link, or says offline.
        A call in flight fails as "session closed": lost, as it should.
        """
        current = asyncio.current_task()
        for task in list(self.holders):
            if task is not current:
                task.cancel()
        self.mux.close_all()
        self.calls.close_all()
        self.streams.close_all()


class SatelliteHub:
    """The live links, one per satellite name."""

    def __init__(self) -> None:
        self._links: dict[str, SatelliteLink] = {}
        self._lock = LoopLock()
        # Callers waiting for a satellite's next connection (``next_link``).
        self._waiting: dict[str, list[asyncio.Future[SatelliteLink]]] = {}

    async def attach(self, link: SatelliteLink) -> SatelliteLink | None:
        """Make ``link`` the satellite's connection; returns the one it replaces."""
        async with self._lock:
            old = self._links.get(link.name)
            self._links[link.name] = link
        for waiter in self._waiting.pop(link.name, []):
            # One of a loop that is gone (a test's) is skipped, never resolved.
            if not waiter.done() and not waiter.get_loop().is_closed():
                waiter.set_result(link)
        return old

    async def next_link(
        self, name: str, after: SatelliteLink, timeout: float
    ) -> SatelliteLink | None:
        """The connection of ``name`` that follows ``after``, within ``timeout``."""
        current = self._links.get(name)
        if current is not None and current is not after:
            return current
        waiter: asyncio.Future[SatelliteLink] = asyncio.get_running_loop().create_future()
        self._waiting.setdefault(name, []).append(waiter)
        try:
            return await asyncio.wait_for(waiter, timeout)
        except TimeoutError:
            return None
        finally:
            waiters = self._waiting.get(name, [])
            if waiter in waiters:
                waiters.remove(waiter)
            if not waiters:
                self._waiting.pop(name, None)

    async def detach(self, link: SatelliteLink) -> bool:
        """Forget ``link``, unless a newer connection already replaced it."""
        async with self._lock:
            if self._links.get(link.name) is not link:
                return False
            del self._links[link.name]
            return True

    def link(self, name: str) -> SatelliteLink | None:
        return self._links.get(name)

    def online(self, name: str) -> bool:
        return name in self._links

    def links(self) -> list[SatelliteLink]:
        return list(self._links.values())


_hub = SatelliteHub()


def get_hub() -> SatelliteHub:
    return _hub


@asynccontextmanager
async def satellite_session(name: str) -> AsyncIterator[ClientSession]:
    """An uninitialized MCP session with satellite ``name`` over its live link."""
    link = _hub.link(name)
    if link is None:
        raise SatelliteOffline(name)
    session_id = secrets.token_hex(8)
    try:
        read, write = link.mux.open(session_id)
    except ChannelClosed as exc:
        raise SatelliteOffline(name) from exc
    holder = asyncio.current_task()
    if holder is not None:
        link.holders.add(holder)
    try:
        await link.send(frames.encode("open", session=session_id))
        async with ClientSession(read, write) as session:
            yield session
    finally:
        if holder is not None:
            link.holders.discard(holder)
        link.mux.close(session_id)
        with contextlib.suppress(Exception):
            await link.send(frames.encode("close", session=session_id))

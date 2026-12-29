"""MCP sessions multiplexed over one satellite channel, on either side.

Each MCP session gets the pair of memory streams an MCP ``ClientSession`` (on
the gateway) or server (on the satellite) reads and writes, as the SDK's stdio
transport does; its messages travel as ``mcp`` frames tagged with the session
id. Closing the channel closes every session's read stream, so a request still
waiting for its answer fails instead of hanging.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import anyio
import mcp_types as types
from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream
from mcp.shared.message import SessionMessage

from precursor.backend.services.satellites import frames

logger = logging.getLogger(__name__)

Send = Callable[[str], Awaitable[None]]
ReadStream = MemoryObjectReceiveStream[SessionMessage | Exception]
WriteStream = MemoryObjectSendStream[SessionMessage]
_BUFFER = 64


class ChannelClosed(ConnectionError):
    """The channel is gone: no new MCP session can start on it."""


@dataclass
class _Session:
    inbound: MemoryObjectSendStream[SessionMessage | Exception]
    pump: asyncio.Task[None]


def _parse(message: dict[str, Any]) -> SessionMessage | Exception:
    try:
        return SessionMessage(types.jsonrpc_message_adapter.validate_python(message, by_name=False))
    except ValueError as exc:
        return exc  # the session surfaces it, as the stdio transport does


class McpMux:
    def __init__(self, send: Send) -> None:
        self._send = send
        self._sessions: dict[str, _Session] = {}
        self._closed = False

    def open(self, session_id: str) -> tuple[ReadStream, WriteStream]:
        """The streams of a new MCP session ``session_id`` on this channel."""
        if self._closed:
            raise ChannelClosed("The satellite channel is closed.")
        if session_id in self._sessions:
            raise ValueError(f"MCP session {session_id!r} is already open")
        inbound, read = anyio.create_memory_object_stream[SessionMessage | Exception](_BUFFER)
        write, outbound = anyio.create_memory_object_stream[SessionMessage](_BUFFER)
        pump = asyncio.create_task(self._pump(session_id, outbound))
        self._sessions[session_id] = _Session(inbound=inbound, pump=pump)
        return read, write

    def has(self, session_id: str) -> bool:
        return session_id in self._sessions

    async def _pump(
        self, session_id: str, outbound: MemoryObjectReceiveStream[SessionMessage]
    ) -> None:
        async with outbound:
            async for message in outbound:
                payload = message.message.model_dump(by_alias=True, mode="json", exclude_unset=True)
                try:
                    await self._send(frames.encode("mcp", session=session_id, message=payload))
                except Exception as exc:
                    logger.debug("Satellite channel send failed: %s", exc)
                    self.close(session_id)
                    return

    async def feed(self, session_id: str, message: dict[str, Any]) -> None:
        """Hand an incoming ``mcp`` frame to its session; unknown sessions are ignored."""
        session = self._sessions.get(session_id)
        if session is None:
            return
        with contextlib.suppress(anyio.ClosedResourceError, anyio.BrokenResourceError):
            await session.inbound.send(_parse(message))

    def close(self, session_id: str) -> bool:
        session = self._sessions.pop(session_id, None)
        if session is None:
            return False
        session.inbound.close()
        session.pump.cancel()
        return True

    def close_all(self) -> None:
        self._closed = True
        for session_id in list(self._sessions):
            self.close(session_id)

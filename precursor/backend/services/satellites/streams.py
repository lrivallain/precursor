"""Calls and byte streams over a satellite's link, on either side (#703, v3d).

An agent run on a satellite needs more than MCP sessions: the gateway's
Copilot SDK talks to the satellite's Copilot CLI over TCP, and the CLI reaches
the MCP servers the gateway runs for it over stdio. Both are byte streams,
carried here as ``stream_*`` frames (base64 chunks), next to the MCP sessions
of ``mux``. ``CallMux`` carries the few small requests that set them up.

Closing the channel ends every stream and fails every call in flight.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import contextlib
import logging
import secrets
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from precursor.backend.services.satellites import frames

logger = logging.getLogger(__name__)

Send = Callable[[str], Awaitable[None]]
# Raw bytes per frame: base64 makes it a third larger, far under the frame limit.
CHUNK_BYTES = 256 * 1024
CALL_TIMEOUT_SECONDS = 90.0


class CallFailed(RuntimeError):
    """The other side answered a call with an error, or never answered."""


def new_id() -> str:
    return secrets.token_hex(8)


class CallMux:
    """Requests by id, and their answers."""

    def __init__(self, send: Send) -> None:
        self._send = send
        self._waiting: dict[str, asyncio.Future[Any]] = {}
        self._closed = False

    async def call(
        self, method: str, params: dict[str, Any], timeout: float = CALL_TIMEOUT_SECONDS
    ) -> Any:
        if self._closed:
            raise CallFailed("The link is closed.")
        call_id = new_id()
        future: asyncio.Future[Any] = asyncio.get_running_loop().create_future()
        self._waiting[call_id] = future
        try:
            await self._send(frames.encode("call", id=call_id, method=method, params=params))
            return await asyncio.wait_for(future, timeout)
        except TimeoutError as exc:
            raise CallFailed(f"No answer to {method}.") from exc
        finally:
            self._waiting.pop(call_id, None)

    def answer(self, frame: dict[str, Any]) -> None:
        future = self._waiting.get(str(frame["id"]))
        if future is None or future.done():
            return
        if frame.get("error") is not None:
            future.set_exception(CallFailed(str(frame["error"])))
        else:
            future.set_result(frame.get("result"))

    async def serve(
        self, frame: dict[str, Any], handler: Callable[[str, dict[str, Any]], Awaitable[Any]]
    ) -> None:
        """Answer one incoming call with ``handler``; its error is sent as text."""
        params = frame.get("params")
        try:
            result = await handler(str(frame["method"]), params if isinstance(params, dict) else {})
        except Exception as exc:
            await self._send(frames.encode("reply", id=frame["id"], error=str(exc) or "failed"))
            return
        await self._send(frames.encode("reply", id=frame["id"], result=result))

    def close_all(self) -> None:
        self._closed = True
        for future in self._waiting.values():
            if not future.done():
                future.set_exception(CallFailed("The link closed."))


# What a stream's check returns: what to pass on, and what to answer the sender.
Check = Callable[[bytes], tuple[bytes, bytes]]
# Cuts what one end writes into whole messages (what is left waits for more),
# so an answer the other side's check sends back never lands inside one.
Split = Callable[[bytes], list[bytes]]
# Bytes a stream may hold for its writer before it is ended (a peer that sends
# faster than the other end reads can't fill this process's memory).
MAX_QUEUED_BYTES = 64 * 1024 * 1024


@dataclass
class _Stream:
    inbound: asyncio.Queue[bytes | None] = field(default_factory=asyncio.Queue)
    tasks: list[asyncio.Task[None]] = field(default_factory=list)
    queued: int = 0
    on_end: Callable[[], None] | None = None
    # Held while a whole message, or a check's answer, goes out.
    sending: asyncio.Lock = field(default_factory=asyncio.Lock)


class StreamMux:
    """Byte streams by id: each one bridged to a local reader and writer."""

    def __init__(self, send: Send) -> None:
        self._send = send
        self._streams: dict[str, _Stream] = {}
        self._closed = False

    def has(self, stream_id: str) -> bool:
        return stream_id in self._streams

    async def open(self, stream_id: str, kind: str, **fields: Any) -> None:
        """Ask the other side for a stream (it answers with data, or a close)."""
        self._register(stream_id)
        await self._send(frames.encode("stream_open", stream=stream_id, kind=kind, **fields))

    def _register(self, stream_id: str) -> _Stream:
        if self._closed:
            raise ConnectionError("The satellite link is closed.")
        if stream_id in self._streams:
            raise frames.FrameError(f"Stream {stream_id!r} is already open")
        stream = self._streams[stream_id] = _Stream()
        return stream

    def accept(self, stream_id: str) -> None:
        """Take a stream the other side opened."""
        self._register(stream_id)

    def bridge(
        self,
        stream_id: str,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        check: Check | None = None,
        on_end: Callable[[], None] | None = None,
        split: Split | None = None,
    ) -> None:
        """Pump the stream both ways until either end closes.

        ``check`` sees what arrives from the other side before it is written:
        it returns what to pass on and what to answer back, or raises to end
        the stream; ``split`` (given with it) keeps what goes out in whole
        messages around those answers. ``on_end`` is told once the stream is
        over.
        """
        stream = self._streams.get(stream_id)
        if stream is None:
            writer.close()
            return
        stream.on_end = on_end
        stream.tasks = [
            asyncio.create_task(self._outbound(stream_id, stream, reader, split)),
            asyncio.create_task(self._inbound(stream_id, stream, writer, check)),
        ]

    async def _outbound(
        self,
        stream_id: str,
        stream: _Stream,
        reader: asyncio.StreamReader,
        split: Split | None,
    ) -> None:
        error: str | None = None
        try:
            while chunk := await reader.read(CHUNK_BYTES):
                for message in split(chunk) if split is not None else [chunk]:
                    async with stream.sending:
                        await self._send_data(stream_id, message)
        except (OSError, ConnectionError, ValueError) as exc:
            error = str(exc) or "read failed"
        finally:
            await self._end(stream_id, error)

    async def _send_data(self, stream_id: str, data: bytes) -> None:
        for start in range(0, len(data), CHUNK_BYTES):
            encoded = base64.b64encode(data[start : start + CHUNK_BYTES]).decode("ascii")
            await self._send(frames.encode("stream_data", stream=stream_id, data=encoded))

    async def _inbound(
        self,
        stream_id: str,
        stream: _Stream,
        writer: asyncio.StreamWriter,
        check: Check | None,
    ) -> None:
        try:
            while (data := await stream.inbound.get()) is not None:
                stream.queued -= len(data)
                passed, answer = check(data) if check is not None else (data, b"")
                if answer:
                    async with stream.sending:
                        await self._send_data(stream_id, answer)
                writer.write(passed)
                await writer.drain()
        except Exception as exc:
            logger.info("Stream %s refused or failed: %s", stream_id, exc)
            await self._end(stream_id, str(exc) or "refused")
        finally:
            writer.close()

    async def feed(self, frame: dict[str, Any]) -> None:
        stream = self._streams.get(str(frame["stream"]))
        if stream is None:
            return
        try:
            data = base64.b64decode(frame["data"], validate=True)
        except (binascii.Error, ValueError) as exc:
            raise frames.FrameError("Stream data is not base64") from exc
        stream.queued += len(data)
        if stream.queued > MAX_QUEUED_BYTES:
            logger.warning("Stream %s fell too far behind; ended.", frame["stream"])
            await self._end(str(frame["stream"]), "too much data waiting")
            return
        stream.inbound.put_nowait(data)

    def ended(self, frame: dict[str, Any]) -> None:
        """The other side closed the stream: end it here, once the data is written."""
        stream = self._streams.get(str(frame["stream"]))
        if stream is not None:
            stream.inbound.put_nowait(None)
            if not stream.tasks:  # never bridged (refused at once)
                self._streams.pop(str(frame["stream"]), None)

    async def _end(self, stream_id: str, error: str | None) -> None:
        stream = self._streams.pop(stream_id, None)
        if stream is None:
            return
        stream.inbound.put_nowait(None)
        _told(stream)
        with contextlib.suppress(Exception):
            fields: dict[str, Any] = {"error": error} if error else {}
            await self._send(frames.encode("stream_close", stream=stream_id, **fields))

    def drop(self, stream_id: str) -> None:
        """Forget a stream that was taken but couldn't be bridged."""
        self._streams.pop(stream_id, None)

    async def refuse(self, stream_id: str, error: str) -> None:
        """Answer a stream the other side opened with a close."""
        with contextlib.suppress(Exception):
            await self._send(frames.encode("stream_close", stream=stream_id, error=error))

    def close_all(self) -> None:
        self._closed = True
        for stream_id, stream in list(self._streams.items()):
            stream.inbound.put_nowait(None)
            for task in stream.tasks:
                task.cancel()
            self._streams.pop(stream_id, None)
            _told(stream)


def _told(stream: _Stream) -> None:
    """Tell the stream's owner it is over, once."""
    on_end, stream.on_end = stream.on_end, None
    if on_end is not None:
        with contextlib.suppress(Exception):
            on_end()

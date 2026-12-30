"""The calls this satellite ran recently, by the gateway's id (ADR-0003 §4, #703 v3e).

A call is never run twice. When the link drops after the gateway sent a call,
the gateway can't tell whether it ran; once the link is back, it sends the same
call again with the same id (``_meta["precursor/call_id"]``). The journal
answers that one from what it kept: the result, or the call still running,
whose result it returns once it ends. A call with a new id runs, once.

A call runs in a task of its own, so the session that sent it dropping doesn't
cut it short (a tool that used its request context after that would fail; the
satellite's tools don't). Pausing sharing or a sign-out stops the calls still
running, as closing the link did before.

The journal is in memory only (results can hold a file's contents). It keeps
results for ten minutes, within a count and a size; a call whose result gave
way to those caps leaves a mark until then, so asking for it again says it ran
instead of running it. A satellite that restarted says so with a new
``boot_id`` in ``hello``, and the gateway then answers "outcome unknown".
"""

from __future__ import annotations

import asyncio
import logging
import re
import secrets
import time
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from mcp.types import CallToolRequestParams, CallToolResult, TextContent

logger = logging.getLogger(__name__)

CALL_ID_KEY = "precursor/call_id"
TTL_SECONDS = 600.0
MAX_ENTRIES = 200  # with their results
MAX_BYTES = 20 * 1024 * 1024
# Ids alone, kept until they expire whatever their number: forgetting one early
# could run its call again. Past this many, new calls are refused instead.
MAX_MARKS = 100_000
_CALL_ID = re.compile(r"^[0-9a-f]{32}$")

RAN_ALREADY = (
    "This call already ran on the satellite, and its result is no longer kept. "
    "Precursor doesn't run it again: check its outcome on the satellite."
)
STOPPED = "This call was stopped on the satellite (sharing was paused or signed out)."
CLOSED = "Sharing is paused on this satellite: nothing ran."
FULL = "This satellite ran too many calls in the last ten minutes: nothing ran, try later."
OTHER_TOOL = "This call id was already used for another tool: nothing ran."


def call_id_of(params: CallToolRequestParams) -> str | None:
    """The gateway's id for this call, if it gave a valid one (else: no journal)."""
    meta = params.meta
    value = meta.get(CALL_ID_KEY) if isinstance(meta, dict) else None
    return value if isinstance(value, str) and _CALL_ID.match(value) else None


def _error(text: str) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], is_error=True)


@dataclass
class _Entry:
    tool: str
    task: asyncio.Task[Any] | None  # ``None``: a mark, its result no longer kept
    done_at: float | None = None
    size: int = 0


def _size(result: Any) -> int:
    dump = getattr(result, "model_dump_json", None)
    try:
        return len(dump()) if dump is not None else len(repr(result))
    except Exception:
        return MAX_BYTES  # can't tell: counts as large, so it goes first


class Journal:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.boot_id = secrets.token_hex(16)  # new with each satellite process
        self._clock = clock
        self._entries: OrderedDict[str, _Entry] = OrderedDict()
        # Closed while sharing is paused: no call starts then (``close``).
        self._open = True

    def __len__(self) -> int:
        """The calls whose result it keeps (or that still run)."""
        return sum(1 for e in self._entries.values() if e.task is not None)

    async def run(self, call_id: str, tool: str, work: Callable[[], Awaitable[Any]]) -> Any:
        """``work``'s result, run once for ``call_id`` however often it is asked."""
        self._prune()
        entry = self._entries.get(call_id)
        if entry is None and not self._open:
            return _error(CLOSED)
        if entry is None and len(self._entries) >= MAX_MARKS:
            return _error(FULL)
        if entry is None:
            # Recorded before anything awaits: a second ask finds it and waits.
            task = asyncio.ensure_future(work())
            entry = self._entries[call_id] = _Entry(tool, task)
            task.add_done_callback(lambda done: self._finished(call_id, done))
        else:
            logger.info("Call %s asked again: answered from the journal.", call_id[:8])
        if entry.tool != tool:
            return _error(OTHER_TOOL)
        if entry.task is None:
            return _error(RAN_ALREADY)
        try:
            return await asyncio.shield(entry.task)
        except asyncio.CancelledError:
            if entry.task.cancelled():  # the call was stopped, not this ask
                return _error(STOPPED)
            raise

    def close(self) -> None:
        """Sharing paused, or signed out: no call starts, those running stop."""
        self._open = False
        self.cancel_running()

    def reopen(self) -> None:
        self._open = True

    def cancel_running(self) -> None:
        """Stop every call still running."""
        for entry in self._entries.values():
            if entry.task is not None and not entry.task.done():
                entry.task.cancel()

    def _finished(self, call_id: str, task: asyncio.Task[Any]) -> None:
        entry = self._entries.get(call_id)
        if entry is None or entry.task is not task:
            return
        entry.done_at = self._clock()
        if not task.cancelled() and task.exception() is None:
            entry.size = _size(task.result())
        self._prune()

    def _prune(self) -> None:
        """Forget what expired; past the caps, the oldest finished results give way
        to a mark. A running call is never dropped."""
        now = self._clock()
        for call_id, entry in list(self._entries.items()):
            if entry.done_at is not None and now - entry.done_at >= TTL_SECONDS:
                del self._entries[call_id]
        kept = [e for e in self._entries.values() if e.task is not None]
        count, total = len(kept), sum(e.size for e in kept)
        for entry in kept:
            if count <= MAX_ENTRIES and total <= MAX_BYTES:
                break
            if entry.done_at is not None:
                count, total = count - 1, total - entry.size
                entry.task, entry.size = None, 0


def install(server: Any, journal: Journal) -> None:
    """Route ``server``'s ``tools/call`` through ``journal`` (an MCPServer)."""
    lowlevel = server._lowlevel_server
    entry = lowlevel.get_request_handler("tools/call")
    if entry is None:
        raise RuntimeError("This MCP server has no tools/call handler to journal.")
    inner = entry.handler

    async def handler(ctx: Any, params: CallToolRequestParams) -> Any:
        call_id = call_id_of(params)
        if call_id is None:
            return await inner(ctx, params)
        return await journal.run(call_id, params.name, lambda: inner(ctx, params))

    lowlevel.add_request_handler("tools/call", entry.params_type, handler)

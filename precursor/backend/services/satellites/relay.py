"""A satellite's tools for this gateway's agents (ADR-0003, issue #703, v3a).

An agent's Copilot CLI takes MCP servers over stdio or HTTP, but a
satellite's tools travel over its WebSocket link, inside this process. So the
app serves each satellite at ``/api/remote/satellites/<name>/mcp`` for its own
agents. A call goes through ``ActiveTools.call_tool``, and so through
``call_satellite``: it is never replayed. The CLI asks before a tool that
isn't marked read-only, from the satellite's own ``readOnlyHint``.

Only this machine's agents get in. A tunneled or LAN request, a ``Host`` that
isn't loopback, and a missing or wrong relay token are refused. A token opens
one satellite only, and is new at every start of the app.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import hmac
import logging
import secrets
import time
from collections import OrderedDict
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import mcp_types as types
from mcp.server.lowlevel import Server
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from starlette.routing import Route
from starlette.types import Receive, Scope, Send

from precursor.backend.config import get_settings
from precursor.backend.services.remote_access.classify import addresses_loopback, is_remote
from precursor.backend.services.satellites import frames
from precursor.backend.services.satellites.hub import SatelliteCallLost, SatelliteOffline

logger = logging.getLogger(__name__)

PATH = "/api/remote/satellites/{name}/mcp"
HEADER = "X-Precursor-Relay"
_SECRET = secrets.token_bytes(32)
# Longer than any turn: an agent's client keeps its MCP session for the whole
# of its live session, which a long workflow step may hold for hours. It is
# also how long a session its client never closed (a crashed CLI) is kept.
_SESSION_IDLE_SECONDS = 24 * 3600
# A request sent again in one MCP session (a client retrying after a lost
# response) never runs twice: its call is remembered, first with its result,
# then as a "ran already" mark, for as long as the session may live.
_RESULT_SECONDS = 15 * 60
_MAX_RESULTS = 200  # results may be large: the oldest give way to a mark
_MAX_SEEN = 10_000
_RAN_ALREADY = (
    "This call already ran on the satellite, and its result is no longer kept. "
    "Precursor doesn't run it again: check its outcome on the satellite."
)
Key = tuple[str, str, Any]  # (MCP session id, satellite, JSON-RPC request id)


def relay_token(name: str) -> str:
    """The token that opens satellite ``name``'s relay, for this process only."""
    return hmac.new(_SECRET, name.encode(), hashlib.sha256).hexdigest()


def relay_url(name: str) -> str | None:
    """Where this process's agents reach ``name``; ``None`` if not over loopback.

    A wildcard bind answers on loopback too. A bind on one other address
    doesn't, and a request from it would read as remote anyway. Only the
    loopback names the gate and the MCP transport accept qualify.
    """
    from precursor.backend.services.mcp.precursor_server import is_loopback_host

    cfg = get_settings()
    wildcard = {"": "127.0.0.1", "0.0.0.0": "127.0.0.1", "localhost": "127.0.0.1", "::": "::1"}
    host = wildcard.get(cfg.host, cfg.host)
    if not is_loopback_host(host):
        return None
    authority = f"[{host}]" if ":" in host else host
    return f"http://{authority}:{cfg.port}{PATH.format(name=name)}"


def _error(text: str) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=True)


def _satellite(ctx: Any) -> str:
    request = ctx.request
    name = request.path_params.get("name") if request is not None else None
    if not isinstance(name, str) or not name:
        raise ValueError("No satellite named in the request.")
    return name


def _tool(tool: Any) -> types.Tool:
    hint = None if tool.read_only is None else types.ToolAnnotations(read_only_hint=tool.read_only)
    return types.Tool(
        name=tool.name,
        description=tool.description,
        input_schema=tool.input_schema,
        annotations=hint,
    )


async def _catalogue(name: str) -> list[Any]:
    """The satellite's tools: live, or the last ones it listed while it is offline."""
    from precursor.backend.services.mcp.client import get_mcp_client_manager

    manager = get_mcp_client_manager()
    async with manager.acquired([name], advertise_cached=True) as active:
        return [t for t in active.tools if t.server == name]


async def _list_tools(ctx: Any, _params: Any) -> types.ListToolsResult:
    return types.ListToolsResult(tools=[_tool(t) for t in await _catalogue(_satellite(ctx))])


async def call(name: str, tool: str, arguments: dict[str, Any]) -> types.CallToolResult:
    """Run one tool of satellite ``name``; every failure is a tool error the agent reads."""
    from precursor.backend.services.mcp.client import get_mcp_client_manager

    manager = get_mcp_client_manager()
    try:
        async with manager.acquired([name], advertise_cached=True) as active:
            if not any(t.server == name and t.name == tool for t in active.tools):
                why = dict(active.unavailable).get(name)
                return _error(
                    f"Satellite '{name}' has no tool '{tool}'" + (f": {why}" if why else ".")
                )
            result = await active.call_tool(name, tool, arguments)
    except (SatelliteOffline, SatelliteCallLost) as exc:
        return _error(str(exc))
    except Exception as exc:
        logger.warning("Satellite %s: %s failed: %s", name, tool, exc)
        return _error(f"{name}.{tool} could not run: {exc}")
    if isinstance(result, types.CallToolResult):
        return result
    return _error(f"{name}.{tool} gave an answer that isn't a tool result.")


def _repeat_key(ctx: Any, name: str) -> Key | None:
    """What tells a request sent again from a new one: its MCP session and id.

    The SDK builds a fresh ``ServerSession`` per request, so the session is
    read from the ``Mcp-Session-Id`` header. Without one (a single exchange),
    nothing can be told apart and every request runs.
    """
    request = ctx.request
    session = request.headers.get("mcp-session-id") if request is not None else None
    if not session or ctx.request_id is None:
        return None
    return session, name, ctx.request_id


async def _call_tool(ctx: Any, params: types.CallToolRequestParams) -> types.CallToolResult:
    name = _satellite(ctx)
    key = _repeat_key(ctx, name)
    seen = _calls.get(key) if key is not None else None
    if seen is not None and seen.task is None:
        return _ran_already()
    task = seen.task if seen is not None else None
    if task is None:
        task = asyncio.create_task(call(name, params.name, dict(params.arguments or {})))
        if key is not None:
            _calls.add(key, task)
    # Shielded: the call isn't cancelled with one of the requests waiting on it.
    # Stopping an agent doesn't stop a command already sent: it runs to its end.
    return await asyncio.shield(task)


@dataclass
class _Seen:
    task: asyncio.Task[types.CallToolResult] | None  # ``None`` once only marked
    done_at: float | None = None


class _Calls:
    """Calls by request: the one running, its result for a while, then a mark."""

    def __init__(self) -> None:
        self._seen: OrderedDict[Key, _Seen] = OrderedDict()

    def __len__(self) -> int:
        return len(self._seen)

    def get(self, key: Key) -> _Seen | None:
        self._prune()
        return self._seen.get(key)

    def add(self, key: Key, task: asyncio.Task[types.CallToolResult]) -> None:
        seen = _Seen(task)
        self._seen[key] = seen
        task.add_done_callback(lambda _done: setattr(seen, "done_at", time.monotonic()))

    def _prune(self) -> None:
        now = time.monotonic()
        done = [(k, s) for k, s in self._seen.items() if s.done_at is not None]
        kept = 0
        for key, seen in reversed(done):  # newest first
            age = now - (seen.done_at or now)
            if age >= _SESSION_IDLE_SECONDS:
                del self._seen[key]  # its session is gone: nothing can send it again
            elif seen.task is not None:
                kept += 1
                if age >= _RESULT_SECONDS or kept > _MAX_RESULTS:
                    seen.task = None
        while len(self._seen) > _MAX_SEEN:
            oldest = next(iter(self._seen))
            if self._seen[oldest].done_at is None:
                break  # still running: never forgotten
            del self._seen[oldest]


_calls = _Calls()


def _ran_already() -> types.CallToolResult:
    return _error(_RAN_ALREADY)


def build_server() -> Server[Any]:
    return Server(
        "satellite-relay",
        instructions="Tools of another machine (a satellite), lent to this gateway.",
        on_list_tools=_list_tools,
        on_call_tool=_call_tool,
    )


async def _refusal(scope: Scope, name: str) -> tuple[int, str] | None:
    if is_remote(scope):
        return 404, "Not Found"  # absent, as the local-only /mcp is
    if not addresses_loopback(scope):
        return 403, "Loopback only."
    sent = ""
    for key, value in scope.get("headers") or ():
        if key.lower() == HEADER.lower().encode():
            sent = value.decode("latin-1")
    if not hmac.compare_digest(sent.encode(), relay_token(name).encode()):
        return 403, "Missing or wrong relay token."
    from precursor.backend.db import SessionLocal
    from precursor.backend.services.app_settings import resolve_mcp_enabled
    from precursor.backend.services.mcp.client import get_mcp_client_manager

    if not get_mcp_client_manager().is_satellite(name):
        return 404, "No such satellite."
    async with SessionLocal() as session:
        enabled = await resolve_mcp_enabled(session)
    if not enabled.get(name):
        return 404, "This satellite's tools are off."
    return None


class _Gate:
    """The relay's ASGI app: refuse, or hand the request to the session manager.

    Its ``Route`` only ever matches HTTP requests.
    """

    def __init__(self, manager: StreamableHTTPSessionManager) -> None:
        self._manager = manager

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        name = str((scope.get("path_params") or {}).get("name") or "")
        refusal = await _refusal(scope, name)
        if refusal is not None:
            status, text = refusal
            headers = [(b"content-type", b"text/plain; charset=utf-8")]
            await send({"type": "http.response.start", "status": status, "headers": headers})
            await send({"type": "http.response.body", "body": text.encode()})
            return
        await self._manager.handle_request(scope, receive, send)


class Relay:
    """The relay's route and its session manager, run for the app's lifetime."""

    def __init__(self) -> None:
        from precursor.backend.services.mcp.precursor_server import _transport_security

        self.manager = StreamableHTTPSessionManager(
            app=build_server(),
            security_settings=_transport_security(),
            session_idle_timeout=_SESSION_IDLE_SECONDS,
            # As much as the link carries: a larger write then fails as a tool
            # error the agent reads (``mux.TOO_LARGE``), not as an HTTP 413.
            max_request_body_size=frames.MAX_FRAME_BYTES,
        )
        self.route = Route(PATH, endpoint=_Gate(self.manager))

    @contextlib.asynccontextmanager
    async def run(self) -> AsyncIterator[None]:
        async with self.manager.run():
            yield

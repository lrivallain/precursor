"""Calls to one MCP server from several conversations (lrivallain/precursor#735).

Over streamable HTTP they run side by side up to ``mcp_http_max_concurrent_calls``;
over stdio one at a time. A recycled session lets the calls already sent on it
end there: none is cut or sent twice. The server is the real test server of
``tests/mcp_elicitation_server.py``; a call waiting on the user's answer is
the slow call.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator

import anyio
import httpx2
import pytest
from mcp import MCPError

from precursor.backend.config import get_settings
from precursor.backend.services import elicitations
from precursor.backend.services.mcp import server_worker
from precursor.backend.services.mcp.client import ActiveTools, MCPClientManager
from precursor.backend.services.mcp.transport import MCPHTTPStatusError, streamable_http_session
from tests import mcp_elicitation_server
from tests.support import serve_asgi
from tests.test_mcp_elicitation import _call, _card, _pool, _serve_http, _text


@pytest.fixture
def cap(monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    def set_cap(value: int) -> None:
        monkeypatch.setattr(get_settings(), "mcp_http_max_concurrent_calls", value)

    return set_cap


@contextlib.asynccontextmanager
async def _waiting_on_a_card(bundle: ActiveTools) -> AsyncIterator[elicitations.Pending]:
    """A call of chat 7 waiting on its card for the whole block, answered after it."""
    call = asyncio.ensure_future(_call(bundle, "confirm", {"subject": "x"}))
    [card] = await _card()
    try:
        yield card
    finally:
        elicitations.answer(card.id, "decline", None)
        assert _text(await call).startswith("decline")


async def _done_soon(task: asyncio.Future[object], seconds: float = 5) -> bool:
    done, _ = await asyncio.wait({task}, timeout=seconds)
    return bool(done)


async def test_an_http_call_runs_while_another_waits_on_the_user() -> None:
    async with _pool("http") as bundle, _waiting_on_a_card(bundle):
        other = asyncio.ensure_future(_call(bundle, "slow", owner=("topic", 2, True)))
        assert await _done_soon(other)
        assert _text(other.result()) == "slow"


async def test_two_questions_at_once_on_one_http_session_each_find_their_conversation() -> None:
    async with _pool("http") as bundle:
        a = asyncio.ensure_future(
            _call(bundle, "confirm", {"subject": "a"}, owner=("chat", 1, True))
        )
        b = asyncio.ensure_future(
            _call(bundle, "confirm", {"subject": "b"}, owner=("topic", 2, True))
        )
        cards = {c.message: c for c in await _card(2)}
        assert (cards["Send a?"].owner.kind, cards["Send a?"].owner.container_id) == ("chat", 1)
        assert (cards["Send b?"].owner.kind, cards["Send b?"].owner.container_id) == ("topic", 2)
        elicitations.answer(cards["Send b?"].id, "cancel", None)
        assert _text(await b).startswith("cancel")
        elicitations.answer(cards["Send a?"].id, "accept", {"ok": True})
        assert _text(await a).startswith("accept ok=True")


async def test_a_cap_of_one_sends_one_call_at_a_time(cap) -> None:  # type: ignore[no-untyped-def]
    cap(1)
    async with _pool("http") as bundle:
        async with _waiting_on_a_card(bundle):
            other = asyncio.ensure_future(_call(bundle, "slow", owner=("topic", 2, True)))
            assert not await _done_soon(other, 0.5)
        assert await _done_soon(other)


async def test_the_cap_holds_calls_beyond_it(cap) -> None:  # type: ignore[no-untyped-def]
    cap(2)
    async with _pool("http") as bundle, _waiting_on_a_card(bundle):
        second = asyncio.ensure_future(
            _call(bundle, "confirm", {"subject": "b"}, owner=("topic", 2, True))
        )
        [_, card_b] = await _card(2)
        third = asyncio.ensure_future(_call(bundle, "slow", owner=("chat", 3, True)))
        assert not await _done_soon(third, 0.5)
        elicitations.answer(card_b.id, "decline", None)
        assert _text(await second).startswith("decline")
        assert await _done_soon(third)


async def test_a_stdio_server_still_takes_one_call_at_a_time() -> None:
    async with _pool("stdio") as bundle:
        async with _waiting_on_a_card(bundle):
            other = asyncio.ensure_future(_call(bundle, "slow", owner=("topic", 2, True)))
            assert not await _done_soon(other, 0.5)
        assert await _done_soon(other)


async def test_a_recycled_session_neither_cuts_nor_replays_what_it_sent(cap) -> None:  # type: ignore[no-untyped-def]
    cap(1)
    async with _pool("http") as bundle:
        worker = bundle.workers["asker"]
        async with _waiting_on_a_card(bundle):
            # Queued behind the card's call: never sent on this session.
            queued = asyncio.ensure_future(_call(bundle, "count", {"tag": "q"}))
            await asyncio.sleep(0.2)
            # Another call found the session dead: the worker is recycled.
            await bundle.manager.recycle_worker("asker", worker)
            assert not worker.alive
            # The queued call went to a fresh session, once.
            assert _text(await asyncio.wait_for(queued, 10)) == "q:1"
            assert bundle.workers["asker"] is not worker
            # The call in flight still waits on its card, on the old session.
            assert elicitations.pending()
        # ...and got its answer there (checked on leaving the block); then the old
        # session closed on its own.
        for _ in range(200):
            if worker._task.done():
                break
            await asyncio.sleep(0.025)
        assert worker._task.done() and worker not in server_worker._DRAINING
    assert mcp_elicitation_server.COUNTS == {"q": 1}


async def test_a_call_stopped_while_it_waits_for_a_slot_is_never_sent(cap) -> None:  # type: ignore[no-untyped-def]
    cap(2)
    async with _pool("http") as bundle:
        async with _waiting_on_a_card(bundle):
            # The second slot is taken too: the next call waits for one.
            hold = asyncio.ensure_future(bundle.workers["asker"].call("hold", {"seconds": 1}))
            await asyncio.sleep(0.2)
            stopped = asyncio.ensure_future(_call(bundle, "count", {"tag": "s"}))
            await asyncio.sleep(0.2)
            stopped.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await stopped
            assert _text(await hold) == "held"
        assert _text(await _call(bundle, "count", {"tag": "after"})) == "after:1"
    assert "s" not in mcp_elicitation_server.COUNTS


@pytest.mark.parametrize(("configured", "used"), [(0, 1), (-3, 1), (4, 4), (99, 16)])
def test_the_setting_is_clamped(cap, configured: int, used: int) -> None:  # type: ignore[no-untyped-def]
    cap(configured)

    class _Manager:
        def is_satellite(self, name: str) -> bool:
            return False

        def get(self, name: str) -> object:
            return type("Entry", (), {"transport": "streamable_http"})()

    worker = object.__new__(server_worker.ServerWorker)
    worker._manager = _Manager()  # type: ignore[assignment]
    worker.name = "asker"
    assert worker._call_limit() == used


async def test_a_call_waiting_for_a_slot_moves_to_the_fresh_session_at_once(cap) -> None:  # type: ignore[no-untyped-def]
    cap(2)
    async with _pool("http") as bundle, _waiting_on_a_card(bundle):
        worker = bundle.workers["asker"]
        second = asyncio.ensure_future(
            _call(bundle, "confirm", {"subject": "b"}, owner=("topic", 2, True))
        )
        [_, card_b] = await _card(2)
        # Both slots taken: this one waits for a slot on the old session.
        waiting = asyncio.ensure_future(_call(bundle, "count", {"tag": "w"}))
        await asyncio.sleep(0.2)
        await bundle.manager.recycle_worker("asker", worker)
        assert _text(await asyncio.wait_for(waiting, 10)) == "w:1"
        elicitations.answer(card_b.id, "decline", None)
        assert _text(await second).startswith("decline")
    assert mcp_elicitation_server.COUNTS == {"w": 1}


async def test_closing_a_worker_answers_a_call_waiting_for_a_slot(cap) -> None:  # type: ignore[no-untyped-def]
    """A reconfigure or shutdown closes at once: what waits for a slot fails, never hangs."""
    cap(2)
    async with _pool("http") as bundle:
        worker = bundle.workers["asker"]
        holds = [asyncio.ensure_future(worker.call("hold", {"seconds": 30})) for _ in range(2)]
        await asyncio.sleep(0.2)
        waiting = asyncio.ensure_future(worker.call("count", {"tag": "w"}))
        await asyncio.sleep(0.2)
        await worker.aclose()
        for call in [*holds, waiting]:
            with pytest.raises(RuntimeError, match="session closed"):
                await asyncio.wait_for(call, 5)
    assert "w" not in mcp_elicitation_server.COUNTS


class _LockingAuth(httpx2.Auth):
    """Holds a lock across each request, as the SDK's OAuth provider does."""

    def __init__(self) -> None:
        self.lock = asyncio.Lock()
        self.requests = 0

    async def async_auth_flow(self, request: httpx2.Request):  # type: ignore[no-untyped-def,override]
        async with self.lock:
            self.requests += 1
            request.headers["Authorization"] = "Bearer t"
            yield request


async def test_an_oauth_style_provider_still_lets_calls_run_side_by_side() -> None:
    """The lock is held until the response's headers: an SSE server sends them at once."""
    auth = _LockingAuth()
    manager = MCPClientManager()
    async with _serve_http() as url:
        manager.register_user_entry(
            name="asker", transport="streamable_http", url=url, auth_provider=auth
        )
        bundle = await manager.acquire(["asker"])
        try:
            async with _waiting_on_a_card(bundle):
                other = asyncio.ensure_future(_call(bundle, "slow", owner=("topic", 2, True)))
                assert await _done_soon(other)
        finally:
            await manager.aclose()
    assert auth.requests > 3


async def test_shutdown_ends_a_draining_worker_at_once() -> None:
    async with _pool("http") as bundle:
        worker = bundle.workers["asker"]
        hold = asyncio.ensure_future(worker.call("hold", {"seconds": 30}))
        await asyncio.sleep(0.2)
        await bundle.manager.recycle_worker("asker", worker)
        # Shutdown: the manager closes draining workers too, without waiting them out.
        await asyncio.wait_for(bundle.manager.aclose(), 5)
        assert worker._task.done()
        with pytest.raises(RuntimeError, match="session closed"):
            await asyncio.wait_for(hold, 5)


def _interleaving_server():  # type: ignore[no-untyped-def]
    """Tool ``a`` answers on an SSE stream, with an error, after ``b`` got a 503."""

    async def app(scope, receive, send):  # type: ignore[no-untyped-def]
        if scope["type"] != "http":
            return
        body = b""
        while True:
            event = await receive()
            body += event.get("body", b"")
            if not event.get("more_body"):
                break
        message = json.loads(body or b"{}")
        if scope["method"] != "POST" or "id" not in message:
            await send({"type": "http.response.start", "status": 202, "headers": []})
            await send({"type": "http.response.body", "body": b""})
            return
        name = message.get("params", {}).get("name")
        reply: dict[str, object] = {"jsonrpc": "2.0", "id": message["id"]}
        if message["method"] == "initialize":
            reply["result"] = {
                "protocolVersion": message["params"]["protocolVersion"],
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "interleave", "version": "1"},
            }
        else:
            reply["error"] = {"code": -32603, "message": f"{name} failed"}
        if name == "b":
            headers = [(b"content-type", b"application/json")]
            await send({"type": "http.response.start", "status": 503, "headers": headers})
            await send({"type": "http.response.body", "body": json.dumps(reply).encode()})
            return
        headers = [(b"content-type", b"text/event-stream")]
        await send({"type": "http.response.start", "status": 200, "headers": headers})
        if name == "a":
            await send({"type": "http.response.body", "body": b": open\n\n", "more_body": True})
            await asyncio.sleep(0.5)  # b's 503 comes back meanwhile
        frame = f"event: message\ndata: {json.dumps(reply)}\n\n".encode()
        await send({"type": "http.response.body", "body": frame})

    return app


async def test_concurrent_calls_keep_their_own_http_status() -> None:
    """A JSON-RPC error on a 200 stream is not tagged with another call's 503
    (which would replay it on a fresh session); the 503 keeps its own."""
    async with (
        serve_asgi(_interleaving_server()) as origin,
        streamable_http_session(f"{origin}/mcp") as session,
    ):
        await session.initialize()
        a = asyncio.ensure_future(session.call_tool("a", {}))
        await asyncio.sleep(0.1)
        with pytest.raises(MCPHTTPStatusError) as b_error:
            await session.call_tool("b", {})
        assert b_error.value.status == 503
        with pytest.raises(MCPError) as a_error:
            await asyncio.wait_for(a, 5)
        assert type(a_error.value) is MCPError
        assert "a failed" in a_error.value.message


@pytest.mark.parametrize("capped", [True, False])
async def test_a_call_scheduled_before_a_retire_is_not_sent(capped: bool) -> None:
    """``start_soon`` ran, the handler hadn't: the drain must still catch it."""

    class _Untouchable:
        def __getattr__(self, name: str) -> object:
            raise AssertionError(f"a retired session was used: {name}")

    async with _pool("http") as bundle:
        worker = bundle.workers["asker"]
        worker.retire()
        future: asyncio.Future[object] = asyncio.get_running_loop().create_future()
        item = server_worker._ToolCall(raw_name="count", args={"tag": "x"}, future=future)
        limiter = anyio.CapacityLimiter(2) if capped else None
        await worker._handle(_Untouchable(), item, limiter)  # type: ignore[arg-type]
        with pytest.raises(RuntimeError, match="session closed"):
            await future
    assert "x" not in mcp_elicitation_server.COUNTS

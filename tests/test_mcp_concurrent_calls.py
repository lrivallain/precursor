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
from collections.abc import AsyncIterator

import pytest

from precursor.backend.config import get_settings
from precursor.backend.services import elicitations
from precursor.backend.services.mcp import server_worker
from precursor.backend.services.mcp.client import ActiveTools
from tests import mcp_elicitation_server
from tests.test_mcp_elicitation import _call, _card, _pool, _text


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
        assert worker._task.done() and worker._task not in server_worker._DRAINING
    assert mcp_elicitation_server.COUNTS == {"q": 1}


async def test_a_call_stopped_while_it_waits_for_a_slot_is_never_sent(cap) -> None:  # type: ignore[no-untyped-def]
    cap(1)
    async with _pool("http") as bundle:
        async with _waiting_on_a_card(bundle):
            stopped = asyncio.ensure_future(_call(bundle, "count", {"tag": "s"}))
            await asyncio.sleep(0.2)
            stopped.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await stopped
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

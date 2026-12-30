"""MCP elicitation end to end: a real server asks during a call (lrivallain/precursor#730).

The server (``tests/mcp_elicitation_server.py``) is served over streamable HTTP
by uvicorn, or spawned over stdio, and reached through Precursor's own client
and warm pool. The "user" answers through ``services/elicitations``, as the
route does.
"""

from __future__ import annotations

import asyncio
import contextlib
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from mcp.types import CallToolResult

from precursor.backend.services import elicitations
from precursor.backend.services.mcp import elicitation
from precursor.backend.services.mcp.client import ActiveTools, MCPClientManager
from tests import mcp_elicitation_server
from tests.support import serve_asgi

SERVER = Path(mcp_elicitation_server.__file__)


@contextlib.asynccontextmanager
async def _serve_http() -> AsyncIterator[str]:
    async with serve_asgi(mcp_elicitation_server.http_app()) as origin:
        yield f"{origin}/mcp"


@contextlib.asynccontextmanager
async def _pool(transport: str) -> AsyncIterator[ActiveTools]:
    manager = MCPClientManager()
    if transport == "http":
        async with _serve_http() as url:
            manager.register_user_entry(name="asker", transport="streamable_http", url=url)
            bundle = await manager.acquire(["asker"])
            try:
                assert not bundle.unavailable, bundle.unavailable
                yield bundle
            finally:
                await manager.aclose()
    else:
        manager.register_user_entry(
            name="asker", transport="stdio", command=sys.executable, args=[str(SERVER)]
        )
        bundle = await manager.acquire(["asker"])
        try:
            assert not bundle.unavailable, bundle.unavailable
            yield bundle
        finally:
            await manager.aclose()


@pytest.fixture
async def http_pool() -> AsyncIterator[ActiveTools]:
    async with _pool("http") as bundle:
        yield bundle


async def _card(count: int = 1) -> list[elicitations.Pending]:
    for _ in range(400):
        waiting = elicitations.pending()
        if len(waiting) >= count:
            return waiting
        await asyncio.sleep(0.025)
    raise AssertionError("no card showed")


def _text(result: CallToolResult) -> str:
    return "\n".join(getattr(block, "text", "") for block in result.content)


async def _call(
    bundle: ActiveTools,
    tool: str,
    args: dict[str, Any] | None = None,
    *,
    owner: tuple[str, int, bool] | None = ("chat", 7, True),
) -> CallToolResult:
    """Call ``tool`` from a turn of ``owner`` (its own task, as a turn has)."""

    async def turn() -> CallToolResult:
        if owner is not None:
            kind, container_id, attended = owner
            elicitations.bind_owner(kind, container_id, attended=attended)  # type: ignore[arg-type]
        result: CallToolResult = await elicitation.call(bundle, "asker", tool, args or {}, tool)
        return result

    return await asyncio.create_task(turn())


@pytest.mark.parametrize("transport", ["http", "stdio"])
async def test_a_form_reaches_its_conversation_and_the_answer_reaches_the_server(
    transport: str,
) -> None:
    async with _pool(transport) as bundle:
        call = asyncio.ensure_future(
            _call(bundle, "confirm", {"subject": "the mail"}, owner=("topic", 3, True))
        )
        [card] = await _card()
        assert (card.owner.kind, card.owner.container_id) == ("topic", 3)
        read = card.read()
        assert read.topic_id == 3 and read.chat_id is None
        assert read.mode == "form" and read.server == "asker" and read.tool == "confirm"
        assert read.message == "Send the mail?"
        assert [(f.name, f.type, f.required) for f in read.fields] == [
            ("ok", "boolean", True),
            ("note", "string", False),
        ]
        elicitations.answer(card.id, "accept", {"ok": True, "note": "hi"})
        result = await call
    assert "accept ok=True note=hi" in _text(result)
    assert 'asked the user "Send the mail?"; the user answered it.' in _text(result)
    assert elicitations.pending() == []


@pytest.mark.parametrize("action", ["decline", "cancel"])
async def test_decline_and_cancel_go_back_as_such(http_pool: ActiveTools, action: str) -> None:
    call = asyncio.ensure_future(_call(http_pool, "confirm", {"subject": "x"}))
    [card] = await _card()
    elicitations.answer(card.id, action, None)  # type: ignore[arg-type]
    result = await call
    assert _text(result).startswith(action)


async def test_an_invalid_answer_is_refused_and_the_card_stays(http_pool: ActiveTools) -> None:
    call = asyncio.ensure_future(_call(http_pool, "confirm", {"subject": "x"}))
    [card] = await _card()
    with pytest.raises(ValueError, match="required"):
        elicitations.answer(card.id, "accept", {"note": "no ok"})
    elicitations.answer(card.id, "accept", {"ok": False})
    with pytest.raises(elicitations.AlreadyAnswered):
        elicitations.answer(card.id, "decline", None)
    assert "accept ok=False" in _text(await call)


async def test_an_unattended_turn_declines_at_once_and_says_why(http_pool: ActiveTools) -> None:
    result = await asyncio.wait_for(
        _call(http_pool, "confirm", {"subject": "x"}, owner=("topic", 3, False)), 10
    )
    text = _text(result)
    assert text.startswith("decline")
    assert "this run is unattended" in text and '"Send x?"' in text
    assert elicitations.pending() == []


async def test_a_call_outside_any_turn_declines(http_pool: ActiveTools) -> None:
    result = await asyncio.wait_for(_call(http_pool, "confirm", {"subject": "x"}, owner=None), 10)
    assert _text(result).startswith("decline")


async def test_a_form_precursor_cannot_show_is_declined(http_pool: ActiveTools) -> None:
    result = await asyncio.wait_for(_call(http_pool, "nested"), 10)
    assert _text(result).startswith("decline")
    assert "isn't one Precursor can show" in _text(result)


async def test_stop_cancels_the_question_and_frees_the_server(http_pool: ActiveTools) -> None:
    call = asyncio.ensure_future(_call(http_pool, "confirm", {"subject": "x"}))
    await _card()
    call.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await call
    for _ in range(200):
        if not elicitations.pending():
            break
        await asyncio.sleep(0.025)
    assert elicitations.pending() == []
    # The serial worker got its answer and is free for the next call.
    assert _text(await asyncio.wait_for(_call(http_pool, "slow"), 10)) == "slow"


async def test_a_question_left_unanswered_is_cancelled(
    http_pool: ActiveTools, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(elicitations, "timeout_seconds", lambda: 0.3)
    result = await asyncio.wait_for(_call(http_pool, "confirm", {"subject": "x"}), 10)
    assert _text(result).startswith("cancel")
    assert "dismissed it without answering" in _text(result)


async def test_calls_of_two_conversations_each_ask_their_own(http_pool: ActiveTools) -> None:
    first = asyncio.ensure_future(
        _call(http_pool, "confirm", {"subject": "a"}, owner=("chat", 1, True))
    )
    [card_a] = await _card()
    second = asyncio.ensure_future(
        _call(http_pool, "confirm", {"subject": "b"}, owner=("topic", 2, True))
    )
    await asyncio.sleep(0.2)
    assert card_a.owner.container_id == 1 and card_a.message == "Send a?"
    elicitations.answer(card_a.id, "decline", None)
    for _ in range(400):
        waiting = [c for c in elicitations.pending() if c is not card_a]
        if waiting:
            break
        await asyncio.sleep(0.025)
    [card_b] = waiting
    assert (card_b.owner.kind, card_b.owner.container_id) == ("topic", 2)
    assert card_b.message == "Send b?"
    elicitations.answer(card_b.id, "cancel", None)
    assert _text(await first).startswith("decline")
    assert _text(await second).startswith("cancel")


async def test_a_stopped_stdio_call_is_not_asked_for() -> None:
    stopped = elicitation.CallScope(owner=None, server="s", tool="t")
    stopped.ended.set()
    session = object()
    with elicitation.serving(session, stopped):
        elicitation.detach()
        assert elicitation._resolve("s", session) is None
    assert session not in elicitation._SERVING


async def test_the_fallback_counts_only_calls_on_the_asking_session() -> None:
    mine = elicitation.CallScope(owner=None, server="s", tool="t")
    asking, other = object(), object()
    # Each check runs as a stdio callback does: in a context with no call's scope.
    # A call no turn made, on another worker of the same server, isn't a candidate.
    with elicitation.serving(asking, mine), elicitation.serving(other, None):
        elicitation.detach()
        assert elicitation._resolve("s", asking) is mine
    # On the asking session, it is: the question may be its own, so nobody is asked.
    with elicitation.serving(asking, mine), elicitation.serving(asking, None):
        elicitation.detach()
        assert elicitation._resolve("s", asking) is None
    assert "couldn't tell which conversation" in mine.notes[0]


async def test_a_stopped_calls_question_never_goes_to_the_live_call_beside_it() -> None:
    stopped = elicitation.CallScope(owner=None, server="s", tool="t")
    live = elicitation.CallScope(owner=None, server="s", tool="t")
    stopped.ended.set()
    session = object()
    # Over HTTP the question comes back in the stopped call's own context.
    with elicitation.serving(session, live), elicitation.serving(session, stopped):
        assert elicitation._resolve("s", session) is None
    assert live.notes == []


async def test_a_question_of_a_call_no_turn_made_is_pinned_on_no_other_call() -> None:
    mine = elicitation.CallScope(owner=None, server="s", tool="t")
    session = object()
    # Over HTTP the question comes back in the context of the call that asked.
    with elicitation.serving(session, mine), elicitation.serving(session, None):
        assert elicitation._resolve("s", session) is None
        assert elicitation.current_scope() is None
    assert mine.notes == []


async def test_a_stdio_question_with_two_calls_in_flight_is_declined() -> None:
    a = elicitation.CallScope(owner=None, server="s", tool="t")
    b = elicitation.CallScope(owner=None, server="s", tool="t")
    session = object()
    with elicitation.serving(session, a), elicitation.serving(session, b):
        elicitation.detach()
        assert elicitation._resolve("s", session) is None
    assert "couldn't tell which conversation" in a.notes[0]


async def test_url_mode_shows_the_host_and_accept_lets_the_call_go_on(
    http_pool: ActiveTools,
) -> None:
    call = asyncio.ensure_future(_call(http_pool, "open_link"))
    [card] = await _card()
    read = card.read()
    assert read.mode == "url" and read.kind == "request"
    assert read.url == mcp_elicitation_server.LINK
    assert read.url_host == "consent.example.com"
    assert read.fields == []
    elicitations.answer(card.id, "accept", {"ignored": 1})
    assert _text(await call).startswith("accept")


async def test_url_required_waits_for_the_server_to_complete_then_retries(
    http_pool: ActiveTools,
) -> None:
    call = asyncio.ensure_future(_call(http_pool, "needs_link"))
    cards = await _card(2)
    assert [(c.read().kind, c.elicitation_id) for c in cards] == [
        ("required", "e-2"),
        ("required", "e-3"),
    ]
    # The user went through both pages: the server says so on its own, the
    # second one first.
    assert _text(await _call(http_pool, "finish_link")) == "finished"
    result = await asyncio.wait_for(call, 10)
    assert _text(result) == "done"


async def test_url_required_in_an_unattended_turn_is_a_tool_error(http_pool: ActiveTools) -> None:
    result = await asyncio.wait_for(_call(http_pool, "needs_link", owner=("topic", 1, False)), 10)
    assert result.is_error is True
    assert "needs the user to open a link" in _text(result) and "unattended" in _text(result)


def test_only_https_links_or_loopback_are_shown() -> None:
    assert elicitations.url_host("https://xn--bcher-kva.example/x") == "xn--bcher-kva.example"
    assert elicitations.url_host("http://localhost:3000/cb") == "localhost"
    assert elicitations.url_host("http://example.com") is None
    assert elicitations.url_host("javascript:alert(1)") is None
    assert elicitations.url_host("https://user:pw@example.com") is None
    assert elicitations.url_host("http://[::1]:3000/cb") == "::1"


def test_a_lookalike_host_is_shown_as_the_name_the_browser_opens() -> None:
    # A Cyrillic e (U+0435) reads as what it is, not as "example".
    assert elicitations.url_host("https://\u0435xample.com/") == "xn--xample-2of.com"
    # A full-width dot is a label separator to the browser: evil.com's subdomain.
    assert elicitations.url_host("https://good.com\u3002evil.com/") == "good.com.evil.com"
    assert elicitations.url_host("https://Example.COM/") == "example.com"
    assert elicitations.url_host("https://a..b/") is None
    # The browser would decode the escape and open good.com.evil.com.
    assert elicitations.url_host("https://good.com%2eevil.com/") is None


def test_the_note_never_hides_a_structured_only_result() -> None:
    from mcp.types import TextContent

    result = CallToolResult(content=[], structured_content={"events": [1, 2]})
    noted = elicitation._with_notes(result, ["asked"])
    assert [b.text for b in noted.content if isinstance(b, TextContent)] == [
        '{"events": [1, 2]}',
        "[Precursor] asked",
    ]
    assert elicitation._with_notes(result, []) is result


@pytest.mark.parametrize(("transport", "carried"), [("http", True), ("stdio", False)])
async def test_http_carries_the_call_with_the_request_and_stdio_falls_back(
    transport: str, carried: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Over HTTP the SDK runs the callback in the context that sent the call, so
    the scope is there even when the server serves several calls at once."""
    seen: list[elicitation.CallScope | None] = []
    resolve = elicitation._resolve

    def spy(server: str, session: object) -> elicitation.CallScope | None:
        seen.append(elicitation.current_scope())
        return resolve(server, session)

    monkeypatch.setattr(elicitation, "_resolve", spy)
    async with _pool(transport) as bundle:
        call = asyncio.ensure_future(_call(bundle, "confirm", {"subject": "x"}))
        [card] = await _card()
        elicitations.answer(card.id, "decline", None)
        await call
    assert (seen[0] is not None) is carried
    if carried:
        assert seen[0] is not None and seen[0].owner == elicitations.Owner("chat", 7, True)


async def test_a_streamed_turn_is_attended_and_a_headless_one_is_not() -> None:
    from precursor.backend.services import turn_lifecycle

    owners: list[elicitations.Owner | None] = []

    async def inner() -> AsyncIterator[dict[str, str]]:
        owners.append(elicitations.current_owner())
        yield {"event": "x", "data": "{}"}

    async for _ in turn_lifecycle.lifecycle_stream("chat", 901, inner()):
        pass
    async for _ in turn_lifecycle.lifecycle_stream("topic", 902, inner(), attended=False):
        pass

    async def headless() -> None:
        owners.append(elicitations.current_owner())

    # A headless turn started from inside an attended one doesn't inherit it.
    elicitations.bind_owner("chat", 1, attended=True)
    await turn_lifecycle.run_tracked("topic", 903, headless)
    assert owners == [
        elicitations.Owner("chat", 901, True),
        elicitations.Owner("topic", 902, False),
        elicitations.Owner("topic", 903, False),
    ]

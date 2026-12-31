"""MCP's stateless revision (2026-07-28) and its input requests (lrivallain/precursor#740).

The SDK's own server (``tests/mcp_elicitation_server.py``) runs keeping a
session or not, behind a recorder that keeps every JSON-RPC request it gets and
can refuse ``server/discover`` or ``initialize`` as other servers would. The
"user" answers through ``services/elicitations``, as the route does.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator
from typing import Any

import pytest
from mcp import ClientSession, MCPError, types

from precursor.backend.config import get_settings
from precursor.backend.services import elicitations
from precursor.backend.services.mcp import elicitation, input_required, negotiation
from precursor.backend.services.mcp.client import ActiveTools, MCPClientManager
from tests import mcp_elicitation_server
from tests.support import read_asgi_body, serve_asgi

CAPABILITIES = "io.modelcontextprotocol/clientCapabilities"
VERSION = "io.modelcontextprotocol/protocolVersion"


class Recorder:
    """An ASGI wrapper keeping the JSON-RPC requests a server receives."""

    def __init__(self, app: Any, *, refuse: str | None = None) -> None:
        self.app = app
        self.refuse = refuse  # "server/discover" or "initialize"
        self.requests: list[dict[str, Any]] = []

    def methods(self) -> list[str]:
        return [r.get("method", "") for r in self.requests]

    def calls(self, tool: str) -> list[dict[str, Any]]:
        return [
            r["params"]
            for r in self.requests
            if r.get("method") == "tools/call" and r["params"]["name"] == tool
        ]

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope["type"] != "http" or scope["method"] != "POST":
            await self.app(scope, receive, send)
            return
        if self.refuse is None:
            await self.app(scope, self._tee(receive), send)
            return
        body = await read_asgi_body(receive)
        message = json.loads(body) if body else {}
        self.requests.append(message)
        if message.get("method") == self.refuse:
            await self._refuse(message, send)
            return
        replayed = False

        async def replay() -> dict[str, Any]:
            nonlocal replayed
            if replayed:
                return dict(await receive())
            replayed = True
            return {"type": "http.request", "body": body, "more_body": False}

        await self.app(scope, replay, send)

    def _tee(self, receive: Any) -> Any:
        """``receive``, keeping the body as the app reads it."""
        body = b""

        async def tee() -> Any:
            nonlocal body
            event = await receive()
            if event["type"] == "http.request":
                body += event.get("body", b"")
                if not event.get("more_body") and body:
                    self.requests.append(json.loads(body))
            return event

        return tee

    async def _refuse(self, message: dict[str, Any], send: Any) -> None:
        if message["method"] == "initialize":  # a server that only speaks 2026-07-28
            error = {
                "code": types.UNSUPPORTED_PROTOCOL_VERSION,
                "message": "Unsupported protocol version",
                "data": {"supported": ["2026-07-28"], "requested": "2025-11-25"},
            }
        else:  # a server that predates server/discover
            error = {"code": types.METHOD_NOT_FOUND, "message": "Method not found"}
        payload = json.dumps({"jsonrpc": "2.0", "id": message["id"], "error": error}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": payload})


@pytest.fixture(autouse=True)
def _fresh() -> None:
    negotiation.forget_all()


@contextlib.asynccontextmanager
async def _server(
    *, stateless: bool, refuse: str | None = None
) -> AsyncIterator[tuple[str, Recorder]]:
    recorder = Recorder(mcp_elicitation_server.http_app(stateless=stateless), refuse=refuse)
    async with serve_asgi(recorder) as origin:
        yield f"{origin}/mcp", recorder


@contextlib.asynccontextmanager
async def _pool(url: str) -> AsyncIterator[ActiveTools]:
    manager = MCPClientManager()
    manager.register_user_entry(name="asker", transport="streamable_http", url=url)
    bundle = await manager.acquire(["asker"])
    try:
        assert not bundle.unavailable, bundle.unavailable
        yield bundle
    finally:
        await manager.aclose()


@pytest.fixture
async def stateless() -> AsyncIterator[tuple[ActiveTools, Recorder]]:
    async with _server(stateless=True) as (url, recorder), _pool(url) as bundle:
        yield bundle, recorder


async def _call(
    bundle: ActiveTools,
    tool: str,
    args: dict[str, Any],
    *,
    owner: tuple[str, int, bool] | None = ("chat", 7, True),
) -> types.CallToolResult:
    """Call ``tool`` from a turn of ``owner`` (its own task, as a turn has)."""

    async def turn() -> types.CallToolResult:
        if owner is not None:
            kind, container_id, attended = owner
            elicitations.bind_owner(kind, container_id, attended=attended)  # type: ignore[arg-type]
        result: types.CallToolResult = await elicitation.call(bundle, "asker", tool, args, tool)
        return result

    return await asyncio.create_task(turn())


async def _cards(count: int = 1) -> list[elicitations.Pending]:
    for _ in range(400):
        waiting = elicitations.pending()
        if len(waiting) >= count:
            return waiting
        await asyncio.sleep(0.025)
    raise AssertionError("no card showed")


def _text(result: types.CallToolResult) -> str:
    return "\n".join(getattr(block, "text", "") for block in result.content)


# --- Which revision -------------------------------------------------------


async def test_a_stateless_server_is_spoken_to_in_the_stateless_revision(
    stateless: tuple[ActiveTools, Recorder],
) -> None:
    bundle, recorder = stateless
    assert recorder.methods()[:2] == ["initialize", "notifications/initialized"]
    assert "server/discover" in recorder.methods()
    url = bundle.manager.get("asker").url  # type: ignore[union-attr]
    assert negotiation.learned("asker", url) == "stateless"
    assert _text(await _call(bundle, "count", {"tag": "a"})) == "a:1"
    # What Precursor can do rides every request, since the server forgets it.
    [params] = recorder.calls("count")
    assert params["_meta"][VERSION] == "2026-07-28"
    elicit = params["_meta"][CAPABILITIES]["elicitation"]
    assert "form" in elicit and "url" in elicit


async def test_a_server_keeping_a_session_stays_on_the_handshake() -> None:
    async with _server(stateless=False) as (url, recorder), _pool(url) as bundle:
        assert "server/discover" not in recorder.methods()
        assert negotiation.learned("asker", url) is None
        # Its in-call questions still reach the card (#734).
        call = asyncio.ensure_future(_call(bundle, "confirm", {"subject": "x"}))
        [card] = await _cards()
        elicitations.answer(card.id, "accept", {"ok": True})
        assert "accept ok=True" in _text(await call)
        assert all(
            VERSION not in (r.get("params") or {}).get("_meta", {}) for r in recorder.requests
        )


async def test_a_stateless_server_refusing_discover_stays_on_the_handshake_and_is_not_asked_again() -> (
    None
):
    async with _server(stateless=True, refuse="server/discover") as (url, recorder):
        async with _pool(url) as bundle:
            assert recorder.methods().count("server/discover") == 1
            assert negotiation.learned("asker", url) == "handshake"
            # The probe left no 2026-07-28 header behind: calls still work.
            assert _text(await _call(bundle, "count", {"tag": "b"})) == "b:1"
            [params] = recorder.calls("count")
            assert VERSION not in params.get("_meta", {})
        recorder.requests.clear()
        async with _pool(url):
            assert "server/discover" not in recorder.methods()
            assert "initialize" in recorder.methods()


async def test_a_learned_stateless_server_connects_with_discover_alone() -> None:
    async with _server(stateless=True) as (url, recorder):
        async with _pool(url):
            pass
        recorder.requests.clear()
        async with _pool(url) as bundle:
            assert "initialize" not in recorder.methods()
            assert recorder.methods()[0] == "server/discover"
            assert _text(await _call(bundle, "count", {"tag": "c"})) == "c:1"


async def test_a_learned_stateless_server_that_stopped_offering_it_falls_back() -> None:
    async with _server(stateless=True, refuse="server/discover") as (url, recorder):
        negotiation._LEARNED[("asker", url)] = "stateless"
        async with _pool(url) as bundle:
            assert recorder.methods()[:2] == ["server/discover", "initialize"]
            assert recorder.methods().count("server/discover") == 1
            assert negotiation.learned("asker", url) == "handshake"
            assert _text(await _call(bundle, "count", {"tag": "d"})) == "d:1"


async def test_a_server_refusing_the_handshake_connects_through_discover() -> None:
    async with (
        _server(stateless=True, refuse="initialize") as (url, recorder),
        _pool(url) as bundle,
    ):
        assert recorder.methods()[:2] == ["initialize", "server/discover"]
        assert negotiation.learned("asker", url) == "stateless"
        assert _text(await _call(bundle, "count", {"tag": "e"})) == "e:1"


async def test_the_setting_keeps_every_server_on_the_handshake(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(get_settings(), "mcp_stateless_protocol", False)
    async with _server(stateless=True) as (url, recorder), _pool(url):
        assert "server/discover" not in recorder.methods()
        assert negotiation.learned("asker", url) is None


class _Probed:
    """A session whose handshake works and whose ``server/discover`` does ``probe``."""

    keeps_session = False
    protocol_version = "2025-11-25"

    def __init__(self, *probes: BaseException | None, held: asyncio.Event | None = None) -> None:
        # One outcome per probe, the last one repeating; ``None`` offers 2026-07-28.
        self.outcomes = list(probes)
        self.held = held
        self.probes = 0

    async def initialize(self) -> None:
        return None

    def adopt(self, result: types.DiscoverResult) -> None:
        return None

    async def send_discover(self, version: str) -> dict[str, Any]:
        self.probes += 1
        if self.held is not None:
            await self.held.wait()
        outcome = self.outcomes.pop(0) if len(self.outcomes) > 1 else self.outcomes[0]
        if outcome is not None:
            raise outcome
        return {"supportedVersions": ["2026-07-28"], "capabilities": {}}


class _Entry:
    name = "probed"
    transport = "streamable_http"
    url = "https://mcp.example.com/mcp"


async def test_a_probe_failing_outright_fails_the_connect_once_and_is_not_sent_again() -> None:
    # A sign-in the probe needs (``WorkIQAuthRequiredError`` is a RuntimeError).
    session = _Probed(RuntimeError("sign in"))
    with pytest.raises(RuntimeError, match="sign in"):
        await negotiation.connect(session, _Entry())  # type: ignore[arg-type]
    assert negotiation.learned(_Entry.name, _Entry.url) == "handshake"
    again = _Probed(None)
    await negotiation.connect(again, _Entry())  # type: ignore[arg-type]
    assert again.probes == 0


async def test_a_probe_without_an_answer_is_sent_again_next_time() -> None:
    session = _Probed(MCPError(types.REQUEST_TIMEOUT, "timed out"))
    await negotiation.connect(session, _Entry())  # type: ignore[arg-type]
    assert session.probes == 1
    assert negotiation.learned(_Entry.name, _Entry.url) is None
    negotiation.forget_all()
    negotiation._LEARNED[(_Entry.name, _Entry.url)] = "stateless"
    await negotiation.connect(session, _Entry())  # type: ignore[arg-type]
    assert session.probes == 2  # once, then the handshake for now
    assert negotiation.learned(_Entry.name, _Entry.url) == "stateless"


async def test_a_probe_never_answered_twice_in_a_row_is_given_up() -> None:
    session = _Probed(MCPError(types.INTERNAL_ERROR, "Server returned an error response"))
    for _ in range(3):
        await negotiation.connect(session, _Entry())  # type: ignore[arg-type]
    assert session.probes == 2
    assert negotiation.learned(_Entry.name, _Entry.url) == "handshake"


async def test_a_learned_server_that_stops_answering_the_probe_is_asked_afresh() -> None:
    key = (_Entry.name, _Entry.url)
    negotiation._LEARNED[key] = "stateless"
    session = _Probed(MCPError(types.REQUEST_TIMEOUT, "timed out"))
    await negotiation.connect(session, _Entry())  # type: ignore[arg-type]
    assert negotiation.learned(*key) == "stateless"  # one miss: kept
    await negotiation.connect(session, _Entry())  # type: ignore[arg-type]
    assert negotiation.learned(*key) is None  # two: found out again on the next connect
    assert session.probes == 2


async def test_an_answered_probe_ends_the_miss_streak() -> None:
    key = (_Entry.name, _Entry.url)
    negotiation._LEARNED[key] = "stateless"
    timeout = MCPError(types.REQUEST_TIMEOUT, "timed out")
    session = _Probed(timeout, None, timeout)
    for _ in range(3):
        await negotiation.connect(session, _Entry())  # type: ignore[arg-type]
    # Miss, answer, miss: never two misses in a row, so the revision is kept.
    assert negotiation.learned(*key) == "stateless"


async def test_a_probe_in_flight_or_cancelled_tells_other_connects_nothing() -> None:
    held = asyncio.Event()
    first = asyncio.ensure_future(
        negotiation.connect(_Probed(MCPError(types.METHOD_NOT_FOUND, "no"), held=held), _Entry())  # type: ignore[arg-type]
    )
    await asyncio.sleep(0.05)
    # Another connect meanwhile isn't told "handshake" by a guess: it probes too.
    assert negotiation.learned(_Entry.name, _Entry.url) is None
    first.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await first
    assert negotiation.learned(_Entry.name, _Entry.url) is None


# --- Input requests -------------------------------------------------------


@pytest.mark.parametrize(
    ("action", "content", "expected"),
    [
        ("accept", {"ok": True}, "sent ok=True"),
        ("decline", None, "decline"),
        ("cancel", None, "cancel"),
    ],
)
async def test_a_question_ending_the_call_is_a_card_and_the_answer_goes_back(
    stateless: tuple[ActiveTools, Recorder],
    action: str,
    content: dict[str, Any] | None,
    expected: str,
) -> None:
    bundle, recorder = stateless
    call = asyncio.ensure_future(
        _call(bundle, "send_mail", {"subject": "the mail"}, owner=("topic", 3, True))
    )
    [card] = await _cards()
    assert (card.owner.kind, card.owner.container_id) == ("topic", 3)
    read = card.read()
    assert read.mode == "form" and read.tool == "send_mail" and read.message == "Send the mail?"
    elicitations.answer(card.id, action, content)  # type: ignore[arg-type]
    result = await call
    assert _text(result).startswith(expected)
    assert '"Send the mail?"' in _text(result)  # the note the model sees
    first, second = recorder.calls("send_mail")
    assert "inputResponses" not in first
    [answer] = second["inputResponses"].values()
    assert answer["action"] == action
    assert second["requestState"]
    assert elicitations.pending() == []


async def test_an_unattended_turn_declines_at_once(stateless: tuple[ActiveTools, Recorder]) -> None:
    bundle, _ = stateless
    result = await asyncio.wait_for(
        _call(bundle, "send_mail", {"subject": "x"}, owner=("topic", 3, False)), 10
    )
    assert _text(result).startswith("decline")
    assert "this run is unattended" in _text(result)
    assert elicitations.pending() == []


async def test_a_question_left_unanswered_is_cancelled(
    stateless: tuple[ActiveTools, Recorder], monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle, recorder = stateless
    monkeypatch.setattr(elicitations, "timeout_seconds", lambda: 0.3)
    result = await asyncio.wait_for(_call(bundle, "send_mail", {"subject": "x"}), 10)
    assert _text(result).startswith("cancel")
    assert "dismissed it without answering" in _text(result)
    [answer] = recorder.calls("send_mail")[1]["inputResponses"].values()
    assert answer["action"] == "cancel"


async def test_stop_cancels_the_question_and_never_sends_the_call_again(
    stateless: tuple[ActiveTools, Recorder],
) -> None:
    bundle, recorder = stateless
    call = asyncio.ensure_future(_call(bundle, "send_mail", {"subject": "x"}))
    await _cards()
    call.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await call
    for _ in range(200):
        if not elicitations.pending():
            break
        await asyncio.sleep(0.025)
    assert elicitations.pending() == []
    await asyncio.sleep(0.3)
    assert len(recorder.calls("send_mail")) == 1
    # The session serves the next call as usual.
    assert _text(await asyncio.wait_for(_call(bundle, "slow", {}), 10)) == "slow"


async def test_calls_side_by_side_each_ask_their_own_conversation(
    stateless: tuple[ActiveTools, Recorder],
) -> None:
    bundle, _ = stateless
    first = asyncio.ensure_future(
        _call(bundle, "send_mail", {"subject": "a"}, owner=("chat", 1, True))
    )
    second = asyncio.ensure_future(
        _call(bundle, "send_mail", {"subject": "b"}, owner=("topic", 2, True))
    )
    cards = {c.message: c for c in await _cards(2)}
    assert (cards["Send a?"].owner.kind, cards["Send a?"].owner.container_id) == ("chat", 1)
    assert (cards["Send b?"].owner.kind, cards["Send b?"].owner.container_id) == ("topic", 2)
    elicitations.answer(cards["Send b?"].id, "accept", {"ok": False})
    elicitations.answer(cards["Send a?"].id, "decline", None)
    assert _text(await first).startswith("decline")
    assert _text(await second).startswith("sent ok=False")


# --- The loop on its own --------------------------------------------------


def _session(
    answers: list[Any], *, sent: list[dict[str, Any]] | None = None, stateless: bool = True
) -> ClientSession:
    """A real session's callbacks, with ``call_tool`` playing a server."""
    session = ClientSession(dispatcher=object(), **elicitation.session_kwargs("asker"))  # type: ignore[arg-type]
    if stateless:
        session._discover_result = types.DiscoverResult(  # type: ignore[call-arg]
            supported_versions=["2026-07-28"], capabilities=types.ServerCapabilities()
        )

    async def call_tool(name: str, args: dict[str, Any], **kwargs: Any) -> Any:
        if sent is not None:
            sent.append(kwargs)
        return answers.pop(0) if len(answers) > 1 else answers[0]

    session.call_tool = call_tool  # type: ignore[method-assign]
    return session


def _asking(request: types.InputRequest) -> types.InputRequiredResult:
    return types.InputRequiredResult(input_requests={"q": request}, request_state="s")


_FORM = types.ElicitRequest(
    params=types.ElicitRequestFormParams(
        message="Again?",
        requested_schema={"type": "object", "properties": {"ok": {"type": "boolean"}}},
    )
)


async def test_a_form_precursor_cannot_show_is_declined_with_a_note() -> None:
    nested = types.ElicitRequest(
        params=types.ElicitRequestFormParams(
            message="Nested?",
            requested_schema={
                "type": "object",
                "properties": {"a": {"type": "object", "properties": {}}},
            },
        )
    )
    sent: list[dict[str, Any]] = []
    session = _session([_asking(nested), types.CallToolResult(content=[])], sent=sent)
    scope = elicitation.CallScope(
        owner=elicitations.Owner("chat", 7, True), server="asker", tool="t"
    )
    with elicitation.serving(session, scope):
        await input_required.call_tool(session, "t", {}, scope=scope)
    assert sent[1]["input_responses"]["q"].action == "decline"
    assert "isn't one Precursor can show" in scope.notes[0]
    assert elicitations.pending() == []


async def test_a_handshake_session_calls_as_before() -> None:
    sent: list[dict[str, Any]] = []
    session = _session([types.CallToolResult(content=[])], sent=sent, stateless=False)
    await input_required.call_tool(session, "t", {})
    assert sent == [{}]  # no ``allow_input_required``: a server asks in the call


async def test_a_server_asking_forever_ends_with_an_error() -> None:
    session = _session([_asking(_FORM)])  # every round asks again
    # No turn: each question is declined at once, so the rounds run fast.
    result = await input_required.call_tool(session, "loop", {})
    assert result.is_error is True
    assert f"after {input_required.MAX_ROUNDS} rounds" in result.content[0].text


async def test_sampling_and_roots_requests_end_the_call_with_an_error() -> None:
    sampling = types.CreateMessageRequest(
        params=types.CreateMessageRequestParams(messages=[], max_tokens=10)
    )
    for request in (sampling, types.ListRootsRequest()):
        session = _session([_asking(request), types.CallToolResult(content=[])])
        result = await input_required.call_tool(session, "t", {})
        assert result.is_error is True
        assert "doesn't offer" in result.content[0].text


async def test_a_plain_result_passes_through() -> None:
    done = types.CallToolResult(content=[types.TextContent(type="text", text="ok")])
    assert await input_required.call_tool(_session([done]), "t", {}) is done

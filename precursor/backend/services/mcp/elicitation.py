"""MCP elicitation on the client side: a server asking the user during a tool call.

Every session Precursor opens declares the capability (``session_kwargs``), so a
server may send ``elicitation/create`` in the middle of a call, or fail a call
with "URL elicitation required" (-32042). The request must reach the
conversation whose turn made the call, though sessions are shared by every
conversation:

* the turn wraps each call in a :class:`CallScope` (``call``), which travels
  with the call to the server's worker task (``server_worker``), and the worker
  binds it around ``session.call_tool`` (``serving``);
* over streamable HTTP the SDK runs the callback in the context that sent the
  call, so the scope is right there, however many calls run side by side;
* over stdio it isn't: the one call the session is serving is the fallback
  (stdio workers stay serial for this). A question that comes with no call's
  context while several run (an HTTP server's standalone stream) is declined.

A turn nobody attends (a scheduled run, a headless turn, no turn at all)
declines at once. Either way the tool result gets a note, so the model knows
what the server asked and what became of it, never the values entered.
The pending requests themselves live in ``services/elicitations.py``.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import partial
from typing import Any

from mcp import MCPError, UrlElicitationRequiredError, types
from mcp.client.session import ClientRequestContext
from mcp.types import URL_ELICITATION_REQUIRED

from precursor.backend.services import elicitations
from precursor.backend.services.elicitations import Owner, Pending
from precursor.backend.services.mcp.elicitation_form import parse_form

logger = logging.getLogger(__name__)

MAX_MESSAGE = 2000
_QUOTE = 200
_OUTCOMES = {
    "accept": "answered it",
    "decline": "declined it",
    "cancel": "dismissed it without answering",
}


@dataclass(eq=False)
class CallScope:
    """One tool call of a turn, and what the user was asked during it."""

    owner: Owner | None
    server: str
    tool: str
    notes: list[str] = field(default_factory=list)
    ended: asyncio.Event = field(default_factory=asyncio.Event)


_SCOPE: ContextVar[CallScope | None] = ContextVar("elicitation_call_scope", default=None)
# session -> the calls running on it now, ``None`` for a call no turn made (the
# stdio fallback). Per session, not per server: with pooling off, two workers of
# one server run side by side, and a question comes from the session it asks on.
_SERVING: dict[object, list[CallScope | None]] = {}


# What ``serving`` binds for a call no turn made (a plugin's, a ticker's): its
# question is declined, and pinned on no other call (#735).
_NO_TURN = CallScope(owner=None, server="", tool="")


def current_scope() -> CallScope | None:
    scope = _SCOPE.get()
    return None if scope is _NO_TURN else scope


def detach() -> None:
    """Forget the call this context was copied from (a server's worker task, which
    a call may have started, outlives it and serves every conversation)."""
    _SCOPE.set(None)


@contextmanager
def serving(session: object, scope: CallScope | None) -> Iterator[None]:
    """Run a call on ``session`` for ``scope`` (inside the server's worker task)."""
    token = _SCOPE.set(_NO_TURN if scope is None else scope)
    calls = _SERVING.setdefault(session, [])
    calls.append(scope)
    try:
        yield
    finally:
        calls.remove(scope)
        if not calls:
            del _SERVING[session]
        _SCOPE.reset(token)


def _quote(message: str) -> str:
    text = " ".join(message.split())
    return text if len(text) <= _QUOTE else f"{text[: _QUOTE - 1]}…"


def _resolve(server: str, session: object) -> CallScope | None:
    scope = _SCOPE.get()
    if scope is _NO_TURN:
        return None  # the question came with a call no turn made
    if scope is not None and scope.server == server:
        # A stopped call's question is its own: never another call's to answer.
        return None if scope.ended.is_set() else scope
    # A call no turn made counts too: the question may be its own.
    calls = [c for c in _SERVING.get(session, []) if c is None or not c.ended.is_set()]
    if len(calls) == 1:
        return calls[0]
    for call in calls:
        if call is None:
            continue
        call.notes.append(
            f"{server} asked for input during a call, but Precursor couldn't tell which "
            "conversation it was for, so it declined."
        )
    return None


def _refuse(scope: CallScope, message: str, why: str) -> types.ElicitResult:
    scope.notes.append(
        f'{scope.server} asked for input ("{_quote(message)}"); {why}, so Precursor declined. '
        "Tell the user what it needed."
    )
    return types.ElicitResult(action="decline")


def _pending(scope: CallScope, params: types.ElicitRequestParams) -> Pending | str:
    """The card for ``params``, or why it can't be shown."""
    assert scope.owner is not None
    message = params.message[:MAX_MESSAGE]
    if isinstance(params, types.ElicitRequestURLParams):
        if elicitations.url_host(params.url) is None:
            return "its link isn't a safe https address"
        return Pending(
            owner=scope.owner,
            kind="request",
            server=scope.server,
            tool=scope.tool,
            message=message,
            url=params.url,
            elicitation_id=params.elicitation_id,
        )
    fields = parse_form(params.requested_schema)
    if fields is None:
        return "its form isn't one Precursor can show (only flat text, number, yes/no and choice fields)"
    return Pending(
        owner=scope.owner,
        kind="request",
        server=scope.server,
        tool=scope.tool,
        message=message,
        fields=fields,
    )


async def _on_elicit(
    server: str, context: ClientRequestContext, params: types.ElicitRequestParams
) -> types.ElicitResult | types.ErrorData:
    scope = _resolve(server, context.session)
    if scope is None:
        logger.info("Declined an elicitation from %s: no conversation to ask", server)
        return types.ElicitResult(action="decline")
    if scope.owner is None or not scope.owner.attended:
        return _refuse(scope, params.message, "this run is unattended and nobody could answer")
    item = _pending(scope, params)
    if isinstance(item, str):
        return _refuse(scope, params.message, item)
    answer = await elicitations.ask(item, ended=scope.ended)
    scope.notes.append(
        f'{server} asked the user "{_quote(item.message)}"; the user {_OUTCOMES[answer.action]}.'
    )
    return types.ElicitResult(action=answer.action, content=answer.content)


async def _on_message(server: str, message: Any) -> None:
    if isinstance(message, types.ElicitCompleteNotification):
        elicitations.complete(server, message.params.elicitation_id)


def session_kwargs(server: str) -> dict[str, Any]:
    """What a ``ClientSession`` of ``server`` needs to answer elicitations."""
    return {
        "elicitation_callback": partial(_on_elicit, server),
        "message_handler": partial(_on_message, server),
    }


def _url_required(exc: BaseException) -> UrlElicitationRequiredError | None:
    if isinstance(exc, UrlElicitationRequiredError):
        return exc
    if isinstance(exc, MCPError) and exc.code == URL_ELICITATION_REQUIRED:
        with suppress(Exception):
            return UrlElicitationRequiredError.from_error(
                types.ErrorData(code=exc.code, message=exc.message, data=exc.data)
            )
    return None


def _error_result(text: str) -> types.CallToolResult:
    return types.CallToolResult(content=[types.TextContent(type="text", text=text)], is_error=True)


async def _complete_urls(scope: CallScope, required: UrlElicitationRequiredError) -> str | None:
    """Show each link the call needs and wait until it's done; why not, if it isn't."""
    if scope.owner is None or not scope.owner.attended:
        return "this run is unattended and nobody could open it"
    if not required.elicitations:
        return "it named no link"
    if any(elicitations.url_host(p.url) is None for p in required.elicitations):
        return "its link isn't a safe https address"
    items = [
        Pending(
            owner=scope.owner,
            kind="required",
            server=scope.server,
            tool=scope.tool,
            message=p.message[:MAX_MESSAGE],
            url=p.url,
            elicitation_id=p.elicitation_id,
        )
        for p in required.elicitations
    ]
    # All shown at once: the server may report them done in any order.
    for answer in await elicitations.ask_all(items, ended=scope.ended):
        if answer.action != "accept":
            return f"the user {_OUTCOMES[answer.action]}"
    return None


def _with_notes(result: Any, notes: list[str]) -> Any:
    content = getattr(result, "content", None)
    if not notes or not isinstance(content, list):
        return result
    blocks = list(content)
    structured = getattr(result, "structured_content", None)
    if structured is not None and not any(isinstance(b, types.TextContent) for b in blocks):
        # The tool loop reads ``structured_content`` only when no text block came
        # back: the note mustn't take its place.
        blocks.append(types.TextContent(type="text", text=json.dumps(structured, default=str)))
    blocks.append(types.TextContent(type="text", text="[Precursor] " + " ".join(notes)))
    return result.model_copy(update={"content": blocks})


async def call(active: Any, server: str, raw_name: str, args: dict[str, Any], tool: str) -> Any:
    """``active.call_tool`` in a scope a server's elicitation can reach.

    A call failing with "URL elicitation required" shows the links, waits for the
    user (or the server's completion notice) and is retried once.
    """
    scope = CallScope(owner=elicitations.current_owner(), server=server, tool=tool)
    token = _SCOPE.set(scope)
    try:
        try:
            result = await active.call_tool(server, raw_name, args)
        except MCPError as exc:
            required = _url_required(exc)
            if required is None:
                raise
            why = await _complete_urls(scope, required)
            if why is not None:
                return _error_result(
                    f"Tool '{tool}' needs the user to open a link from {server} first "
                    f'("{_quote(required.elicitations[0].message if required.elicitations else "")}"); '
                    f"{why}. Tell the user, and don't guess the answer."
                )
            result = await active.call_tool(server, raw_name, args)
        return _with_notes(result, scope.notes)
    finally:
        # Stop, an error or the result: any question still open for this call ends now.
        scope.ended.set()
        _SCOPE.reset(token)

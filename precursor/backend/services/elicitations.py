"""MCP elicitations waiting for the user: a server asking during a tool call.

Unlike an approval (``services/approvals.py``), nothing here is stored: the
server holds its call open while it waits, so a request lives only as long as
that call. Each one is shown as a card in the conversation whose turn made the
call (``GET /api/elicitations``), and ends with the user's answer, a timeout, or
the call ending (Stop, the turn's end, the session closing), whichever comes
first. The MCP client side is ``services/mcp/elicitation.py``.

The turn binds its *owner* (conversation, and whether someone is there to
answer) in its own task: ``turn_lifecycle`` does it for every turn it starts.
"""

from __future__ import annotations

import asyncio
import secrets
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal
from urllib.parse import urlsplit

import anyio

from precursor.backend.clock import utcnow
from precursor.backend.config import get_settings
from precursor.backend.schemas.elicitation import (
    ElicitationAction,
    ElicitationField,
    ElicitationKind,
    ElicitationRead,
    FieldValue,
)
from precursor.backend.services.events import publish_elicitation_changed
from precursor.backend.services.mcp.elicitation_form import check_content

ContainerKind = Literal["topic", "chat"]

# Under the 300 s an MCP HTTP stream may stay silent before the client drops it.
MIN_TIMEOUT_SECONDS = 30
MAX_TIMEOUT_SECONDS = 270


@dataclass(frozen=True, slots=True)
class Owner:
    """The conversation a turn runs in, and whether anyone can answer it."""

    kind: ContainerKind
    container_id: int
    attended: bool


_OWNER: ContextVar[Owner | None] = ContextVar("elicitation_owner", default=None)


def bind_owner(kind: ContainerKind, container_id: int, *, attended: bool) -> None:
    """Make the current context (a turn's own task) the turn of this conversation."""
    _OWNER.set(Owner(kind, container_id, attended))


def current_owner() -> Owner | None:
    return _OWNER.get()


@dataclass(frozen=True, slots=True)
class Answer:
    action: ElicitationAction
    content: dict[str, FieldValue] | None = None


class AlreadyAnswered(Exception):
    """The request was answered (or ended) before this answer came in."""


@dataclass(eq=False)
class Pending:
    """One request shown to the user."""

    owner: Owner
    kind: ElicitationKind
    server: str
    tool: str | None
    message: str
    fields: list[ElicitationField] = field(default_factory=list)
    url: str | None = None
    # The server's own id, matched by its completion notification.
    elicitation_id: str | None = None
    id: str = field(default_factory=lambda: secrets.token_urlsafe(12))
    created_at: datetime = field(default_factory=utcnow)
    expires_at: datetime | None = None
    answer: asyncio.Future[Answer] | None = None

    @property
    def mode(self) -> Literal["form", "url"]:
        return "url" if self.url is not None else "form"

    def read(self) -> ElicitationRead:
        return ElicitationRead(
            id=self.id,
            kind=self.kind,
            mode=self.mode,
            topic_id=self.owner.container_id if self.owner.kind == "topic" else None,
            chat_id=self.owner.container_id if self.owner.kind == "chat" else None,
            server=self.server,
            tool=self.tool,
            message=self.message,
            fields=self.fields,
            url=self.url,
            url_host=url_host(self.url) if self.url else None,
            created_at=self.created_at,
            expires_at=self.expires_at or self.created_at,
        )


_PENDING: dict[str, Pending] = {}


def url_host(url: str) -> str | None:
    """The host to show for ``url``, in punycode: an ``https`` URL, or ``http`` on loopback.

    Punycode, so a lookalike (a Cyrillic "e") reads as the ``xn--`` name it is, and
    a full-width dot reads as the label separator the browser will make of it. A
    percent-escaped host is refused: the browser would decode it. The card shows
    the browser's own reading of the URL (``linkHost``), the host it opens.
    """
    try:
        parts = urlsplit(url)
        host = parts.hostname
        if host and ":" not in host:  # an IPv6 literal has no name to encode
            host = host.encode("idna").decode("ascii").lower()
    except (ValueError, UnicodeError):
        return None
    if not host or "%" in host or parts.username or parts.password:
        return None
    if parts.scheme == "https":
        return host
    if parts.scheme == "http" and host in ("localhost", "127.0.0.1", "::1"):
        return host
    return None


def timeout_seconds() -> float:
    configured = get_settings().mcp_elicitation_timeout_seconds
    return float(min(MAX_TIMEOUT_SECONDS, max(MIN_TIMEOUT_SECONDS, configured)))


async def _publish(owner: Owner) -> None:
    kwargs = (
        {"topic_id": owner.container_id}
        if owner.kind == "topic"
        else {"chat_id": owner.container_id}
    )
    await publish_elicitation_changed(**kwargs, broadcast=True)


async def ask(item: Pending, *, ended: asyncio.Event) -> Answer:
    """Show ``item`` in its conversation and wait for the user's answer.

    ``cancel`` when it times out or ``ended`` is set (the call it belongs to is over).
    """
    return (await ask_all([item], ended=ended))[0]


async def ask_all(items: list[Pending], *, ended: asyncio.Event) -> list[Answer]:
    """Show ``items`` (one conversation's) together and wait for each answer in turn.

    All are open from the start, so a server's completion notice for any of them
    is taken whatever the order. The first answer that isn't ``accept`` ends the
    rest with ``cancel``, as do the shared timeout and ``ended``.
    """
    loop = asyncio.get_running_loop()
    timeout = timeout_seconds()
    deadline = loop.time() + timeout
    for item in items:
        item.answer = loop.create_future()
        item.expires_at = item.created_at + timedelta(seconds=timeout)
        _PENDING[item.id] = item
    ended_wait = asyncio.ensure_future(ended.wait())
    answers: list[Answer] = []
    try:
        await _publish(items[0].owner)
        for item in items:
            assert item.answer is not None
            waits: set[asyncio.Future[Any]] = {item.answer, ended_wait}
            remaining = max(0.0, deadline - loop.time())
            await asyncio.wait(waits, timeout=remaining, return_when=asyncio.FIRST_COMPLETED)
            done = item.answer.done() and not item.answer.cancelled()
            answers.append(item.answer.result() if done else Answer("cancel"))
            if answers[-1].action != "accept":
                break
        return answers + [Answer("cancel")] * (len(items) - len(answers))
    finally:
        ended_wait.cancel()
        for item in items:
            if item.answer is not None and not item.answer.done():
                item.answer.cancel()
            _PENDING.pop(item.id, None)
        # The SDK cancels this task when the session closes: tell the windows anyway.
        with anyio.CancelScope(shield=True):
            await _publish(items[0].owner)


def pending() -> list[Pending]:
    """Every request waiting for an answer, oldest first."""
    return sorted(_PENDING.values(), key=lambda p: p.created_at)


def answer(
    elicitation_id: str, action: ElicitationAction, content: dict[str, FieldValue] | None
) -> Pending:
    """Record the user's answer; the first one wins.

    ``KeyError``: no such request (it ended). ``AlreadyAnswered``: another window
    answered first. ``ValueError``: the form's content doesn't fit its fields.
    """
    item = _PENDING[elicitation_id]
    if item.answer is None or item.answer.done():
        raise AlreadyAnswered(elicitation_id)
    checked = None
    if action == "accept" and item.mode == "form":
        checked = check_content(item.fields, content)
    item.answer.set_result(Answer(action, checked))
    return item


def complete(server: str, elicitation_id: str) -> bool:
    """The server says an out-of-band step is done: its waiting card counts as done."""
    found = False
    for item in list(_PENDING.values()):
        waiting = item.answer is not None and not item.answer.done()
        if waiting and item.server == server and item.elicitation_id == elicitation_id:
            assert item.answer is not None
            item.answer.set_result(Answer("accept"))
            found = True
    return found

"""Sub-session tools (#575): spawn, drive and read other conversations.

The work runs in the app (turns and agent runs live in its event loop): from
the app process the tools call the routes' handlers directly, from a stdio
child they go through the app's local-only REST routes (``routers/sessions``).
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.db import SessionLocal
from precursor.backend.models import AgentSession
from precursor.backend.services.app_settings import resolve_scheduled_run_timeout_seconds
from precursor.backend.services.mcp.precursor_tools._app import app_call
from precursor.backend.services.mcp.precursor_tools._core import _GATED, _section_enabled, mcp
from precursor.backend.services.mcp.precursor_tools.state import _self_agent_id

_SECTION = "sessions"
_POLL_SECONDS = 1.5
_WAITING = frozenset({"queued", "running"})
# Stopped short of an answer: it goes on once the user acts.
_UNFINISHED = frozenset({"needs_approval", "blocked"})

Local = Callable[[AsyncSession], Awaitable[Any]]


async def _call(method: str, path: str, local: Local, payload: dict[str, Any] | None = None) -> Any:
    """The route's answer: in-process when this is the app, else over loopback."""
    from fastapi import HTTPException
    from fastapi.encoders import jsonable_encoder

    from precursor.backend.services.events import is_app_process

    if is_app_process():
        try:
            async with SessionLocal() as session:
                return jsonable_encoder(await local(session))
        except HTTPException as exc:
            return {"error": str(exc.detail)}
    data, error = await app_call(method, path, payload)
    return error if error is not None else data


# Public ids are UUIDs. Checked before one goes into a URL path: from a stdio
# server a crafted id ("../workspaces/...") would otherwise reach another route.
_PUBLIC_ID = re.compile(r"^[0-9A-Fa-f]{8}(-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12}$")


def _bad_id(*ids: str | None) -> dict[str, Any] | None:
    for value in ids:
        if value is not None and not _PUBLIC_ID.match(value):
            return {"error": f"{value!r} is not a conversation id (a UUID)."}
    return None


async def _gate() -> dict[str, Any] | None:
    if not await _section_enabled(_SECTION, strict=True):
        return {"error": _GATED.format(section=_SECTION)}
    return None


async def _caller(conversation_id: str | None) -> str | None:
    """The calling conversation: the agent this server runs for, else the id given.

    An agent can't name another conversation as itself.
    """
    agent_id = _self_agent_id()
    if agent_id is not None:
        async with SessionLocal() as session:
            agent = await session.get(AgentSession, agent_id)
        if agent is not None:
            return agent.public_id
    return conversation_id.strip() if conversation_id else None


async def _status(conversation_id: str) -> Any:
    from precursor.backend.routers import sessions as routes

    return await _call(
        "GET",
        f"/api/sessions/{conversation_id}",
        lambda s: routes.session_status(conversation_id, s),
    )


async def _read(conversation_id: str, since: int | None, limit: int) -> Any:
    from precursor.backend.routers import sessions as routes

    query = f"?limit={limit}" + (f"&since={since}" if since is not None else "")
    return await _call(
        "GET",
        f"/api/sessions/{conversation_id}/messages{query}",
        lambda s: routes.session_messages(conversation_id, since, limit, s),
    )


async def _arm_notify(conversation_id: str) -> Any:
    from precursor.backend.routers import sessions as routes

    return await _call(
        "POST",
        f"/api/sessions/{conversation_id}/notify",
        lambda s: routes.notify_parent(conversation_id, s),
    )


async def _last_reply(conversation_id: str, cursor: int) -> str | None:
    """The newest non-empty assistant message after ``cursor``: the turn's answer."""
    reply = None
    while True:
        page = await _read(conversation_id, cursor, 100)
        messages = page.get("messages", []) if isinstance(page, dict) else []
        for m in messages:
            if m.get("role") == "assistant" and (m.get("content") or "").strip():
                reply = m["content"]
        if len(messages) < 100:
            return reply
        cursor = page.get("next_cursor", cursor)


def _still_working(sent: dict[str, Any], status: dict[str, Any]) -> bool:
    # An agent sent a message reads as running until its run rests (the app
    # tracks the dispatch), so a failed or cancelled start returns at once.
    return status is sent or status.get("status") in _WAITING


async def _wait(
    sent: dict[str, Any], timeout_seconds: float | None, notify: bool
) -> dict[str, Any]:
    """Poll until the conversation rests, then return its answer to what was sent."""
    conversation_id = sent["conversation_id"]
    async with SessionLocal() as session:
        cap = float(await resolve_scheduled_run_timeout_seconds(session))
    deadline = time.monotonic() + min(timeout_seconds or cap, cap)
    # The child was started without a hand-back (the caller waits); arm one when
    # the wait ends before the child does.
    tell = notify and bool(sent.get("parent"))
    status = sent
    while _still_working(sent, status):
        if time.monotonic() >= deadline:
            if tell:
                await _arm_notify(conversation_id)
            return {
                **status,
                "cursor": sent.get("cursor", 0),
                "tree_turns_left": sent.get("tree_turns_left"),
                "error": f"Still {status.get('status')} after the wait. "
                + (
                    "You will get an automatic message when it finishes."
                    if tell
                    else "Check it later with get_session_status."
                ),
            }
        await asyncio.sleep(_POLL_SECONDS)
        status = await _status(conversation_id)
        if "error" in status:
            return dict(status)
    if tell and status.get("status") in _UNFINISHED:
        await _arm_notify(conversation_id)
    reply = await _last_reply(conversation_id, sent.get("cursor") or 0)
    return {
        **status,
        "cursor": sent.get("cursor", 0),
        "tree_turns_left": sent.get("tree_turns_left"),
        "reply": reply,
    }


@mcp.tool()
async def spawn_session(
    kind: Literal["chat", "topic", "agent"],
    prompt: str,
    title: str | None = None,
    parent_conversation_id: str | None = None,
    model: str | None = None,
    role: str | None = None,
    notify_parent: bool = True,
    wait: bool = False,
    timeout_seconds: float | None = None,
) -> dict[str, Any]:
    """Delegate a task to a new chat, topic or agent (a sub-session) and start it.

    ``prompt`` is the child's first message: a complete brief, since it sees
    nothing of this conversation. In a Precursor chat, topic or agent the parent
    is always the conversation you are in (``parent_conversation_id`` is set
    for you); an external MCP host passes it, or spawns a root session.
    ``model`` applies to agents. A topic spawned from a topic sits under it in
    the topic tree.

    By default the call returns at once and, when the child finishes, this
    conversation gets an automatic message with its outcome: end your turn
    rather than polling. ``wait=True`` instead waits for the first answer (up to
    ``timeout_seconds``, capped by the scheduled run timeout) and returns it as
    ``reply``. Refused past the sub-session limits (depth, children, runs, turns
    per tree); ``tree_turns_left`` says how many turns the tree may still start.

    Report the child's ``title`` and ``url`` to the user, not its id.
    """
    if (gated := await _gate()) is not None:
        return gated
    from precursor.backend.routers import sessions as routes
    from precursor.backend.schemas.sub_session import SubSessionSpawn

    parent = await _caller(parent_conversation_id)
    if (bad := _bad_id(parent)) is not None:
        return bad
    payload = {
        "kind": kind,
        "prompt": prompt,
        "title": title,
        "parent_conversation_id": parent,
        "model": model,
        "role": role,
        "notify_parent": notify_parent and not wait,
    }
    try:
        body = SubSessionSpawn(**payload)
    except ValueError as exc:
        return {"error": str(exc)}
    sent = await _call("POST", "/api/sessions", lambda s: routes.spawn_session(body, s), payload)
    if "error" in sent or not wait:
        return dict(sent)
    return await _wait(sent, timeout_seconds, notify_parent)


@mcp.tool()
async def send_to_session(
    conversation_id: str,
    content: str,
    wait: bool = False,
    timeout_seconds: float | None = None,
    notify: bool = True,
) -> dict[str, Any]:
    """Send a message to a chat, topic or agent and start its turn.

    Works on any conversation by its ``conversation_id``; a sub-session you spawned
    reports back when it finishes (unless ``notify=False``). Answers ``busy`` while
    a turn is running there. ``wait=True`` waits for the answer and returns it as
    ``reply``; ``cursor`` marks where the answer starts for ``read_session``. A send
    to a sub-session counts against its tree's turns (``tree_turns_left``).
    """
    if (gated := await _gate()) is not None:
        return gated
    from precursor.backend.routers import sessions as routes
    from precursor.backend.schemas.sub_session import SubSessionSend

    if (bad := _bad_id(conversation_id)) is not None:
        return bad
    payload = {"content": content, "notify": notify and not wait}
    try:
        body = SubSessionSend(**payload)
    except ValueError as exc:
        return {"error": str(exc)}
    sent = await _call(
        "POST",
        f"/api/sessions/{conversation_id}/send",
        lambda s: routes.send_to_session(conversation_id, body, s),
        payload,
    )
    if "error" in sent or not wait:
        return dict(sent)
    return await _wait(sent, timeout_seconds, notify)


@mcp.tool()
async def get_session_status(conversation_id: str) -> dict[str, Any]:
    """A conversation's status (queued, running, needs_approval, blocked, failed,
    cancelled or idle), its newest message id, its parent and how many children it has."""
    if (gated := await _gate()) is not None:
        return gated
    if (bad := _bad_id(conversation_id)) is not None:
        return bad
    return dict(await _status(conversation_id))


@mcp.tool()
async def read_session(
    conversation_id: str, since_message_id: int | None = None, limit: int = 20
) -> dict[str, Any]:
    """Read a conversation's user and assistant messages after ``since_message_id``.

    Pass the previous ``next_cursor`` to read only what is new.
    """
    if (gated := await _gate()) is not None:
        return gated
    if (bad := _bad_id(conversation_id)) is not None:
        return bad
    return dict(await _read(conversation_id, since_message_id, max(1, min(limit, 100))))


@mcp.tool()
async def list_sub_sessions(parent_conversation_id: str | None = None) -> dict[str, Any]:
    """The sub-sessions a conversation spawned, with their status (an agent may omit the id)."""
    if (gated := await _gate()) is not None:
        return gated
    from precursor.backend.routers import sessions as routes

    parent = await _caller(parent_conversation_id)
    if parent is None:
        return {"error": "Pass parent_conversation_id (this conversation's id)."}
    if (bad := _bad_id(parent)) is not None:
        return bad
    found = await _call(
        "GET",
        f"/api/sessions/{parent}/children",
        lambda s: routes.session_children(parent, s),
    )
    if isinstance(found, dict):
        return found
    return {"parent_conversation_id": parent, "sub_sessions": found, "count": len(found)}


@mcp.tool()
async def cancel_session(conversation_id: str, cascade: bool = True) -> dict[str, Any]:
    """Stop a conversation's running turn or agent run, and (``cascade``) its sub-sessions.

    Queued sub-sessions are dropped. Nobody is notified: you asked for it.
    """
    if (gated := await _gate()) is not None:
        return gated
    from precursor.backend.routers import sessions as routes

    if (bad := _bad_id(conversation_id)) is not None:
        return bad
    return dict(
        await _call(
            "POST",
            f"/api/sessions/{conversation_id}/cancel?cascade={str(cascade).lower()}",
            lambda s: routes.cancel_session(conversation_id, cascade, s),
        )
    )

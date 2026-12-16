"""A plugin's chat parked on an approval: what waits, the user's answer, the rest of the turn.

``ask_assistant`` runs a headless turn that may stop on a call needing the
user's approval (a gated tool call, or the model's own ``request_approval``).
These helpers let the plugin that owns the chat carry on without the page: read
what is asked, record the answer as the approval card does, and run the rest of
the turn headless, as ``ask_assistant`` runs a new one.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Collection
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any, Literal, cast

import anyio
from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.db import SessionLocal
from precursor.backend.models.tool_approval import (
    APPROVAL_KIND_INTENT,
    APPROVAL_PENDING,
    ToolApproval,
)
from precursor.backend.services import approvals as approval_service
from precursor.backend.services import turn_lifecycle
from precursor.backend.services.events import (
    broadcast_events,
    publish_approval_changed,
    publish_mcp_auth_required,
)
from precursor.backend.services.plugin_chats import owned_chat
from precursor.backend.services.plugin_conversations import (
    AssistantAnswer,
    PluginConversationError,
)

logger = logging.getLogger(__name__)

Risk = Literal["low", "medium", "high"]
#: Hears the resumed turn's text as the model writes it (``ask_assistant``'s ``on_text``).
TextListener = Callable[[str], Awaitable[None]]
_RISKS: frozenset[str] = frozenset({"low", "medium", "high"})


@dataclass(frozen=True)
class PendingApproval:
    """A call waiting for the user's answer.

    ``kind`` is ``"tool"`` for a gated tool call (``server`` names its server),
    ``"intent"`` for the model's own ``request_approval``, whose ``action``,
    ``reason`` and ``risk`` are read from its arguments. A tool call's
    ``reason`` says why it must wait. ``arguments`` is the call's raw JSON.
    ``expires_at`` is when it is denied unanswered, if ever (only an
    unattended topic run sets one, so a chat's calls wait until answered).
    """

    id: int
    kind: Literal["tool", "intent"]
    tool_name: str
    server: str
    arguments: str
    action: str | None
    reason: str | None
    risk: Risk | None
    expires_at: datetime | None


def _text(value: Any) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def _pending(row: ToolApproval) -> PendingApproval:
    action = risk = None
    reason = row.reason
    if row.kind == APPROVAL_KIND_INTENT:
        try:
            parsed = json.loads(row.arguments or "{}")
        except json.JSONDecodeError:
            parsed = {}
        args = parsed if isinstance(parsed, dict) else {}
        action, reason = _text(args.get("action")), _text(args.get("reason"))
        # Not checked against the tool's enum by every provider: any JSON value.
        given = args.get("risk")
        risk = cast(Risk, given) if isinstance(given, str) and given in _RISKS else None
    return PendingApproval(
        id=row.id,
        kind="intent" if row.kind == APPROVAL_KIND_INTENT else "tool",
        tool_name=row.tool_name,
        server=row.server,
        arguments=row.arguments,
        action=action,
        reason=reason,
        risk=risk,
        expires_at=row.expires_at,
    )


async def pending_approvals(
    session: AsyncSession, owner: str, chat_id: int
) -> list[PendingApproval]:
    """The calls of ``owner``'s chat waiting for the user, oldest first."""
    await owned_chat(session, owner, chat_id)
    rows = await approval_service.list_approvals(session, "chat", chat_id)
    return [_pending(r) for r in rows if r.status == APPROVAL_PENDING]


async def decide_approval(
    session: AsyncSession,
    owner: str,
    chat_id: int,
    approval_id: int,
    *,
    approve: bool,
    feedback: str | None = None,
) -> int:
    """Answer one waiting call of ``owner``'s chat, for this call only, as the
    approval card does; open views of the chat update. Returns how many still wait.

    ``feedback`` is the user's note, which the model reads with the answer.
    """
    await owned_chat(session, owner, chat_id)
    try:
        await approval_service.decide(
            session, "chat", chat_id, approval_id, approve=approve, feedback=feedback
        )
    except HTTPException as exc:
        already = exc.status_code == status.HTTP_409_CONFLICT
        raise PluginConversationError(
            "That approval was already answered." if already else "No such approval in this chat."
        ) from exc
    # To every window, the caller's too: it has no copy of core's card to update.
    with broadcast_events():
        await publish_approval_changed(chat_id=chat_id)
    counts = await approval_service.pending_counts(session, "chat", [chat_id])
    return counts.get(chat_id, 0)


class _Heard:
    """What a resumed turn's events say: its reply, a new approval, an error;
    its text told to ``on_text`` as it streams (as ``turn._heard`` does)."""

    def __init__(self, on_text: TextListener | None) -> None:
        self.on_text = on_text
        self.reply: str | None = None
        self.awaiting_approval = False
        self.error: str | None = None

    async def take(self, evt: dict[str, str]) -> None:
        name = evt.get("event")
        if name not in ("delta", "done", "approval_required", "error", "mcp_auth_required"):
            return
        data = json.loads(evt.get("data") or "{}")
        if name == "delta" and self.on_text is not None:
            try:
                await self.on_text(str(data.get("content", "")))
            except Exception:
                logger.exception("Plugin resume: a text listener failed; it hears no more")
                self.on_text = None
        elif name == "done":
            self.reply = str(data.get("content") or "")
        elif name == "approval_required":
            self.awaiting_approval = True
        elif name == "error":
            self.error = str(data.get("message") or "The turn failed.")
        elif name == "mcp_auth_required":
            # No page shows this stream's sign-in prompt: raise the app-wide
            # banner instead, as a headless turn does.
            with broadcast_events():
                await publish_mcp_auth_required(
                    str(data.get("server", "")), str(data.get("message", ""))
                )


async def _start_resume(
    owner: str, chat_id: int, servers: Collection[str] | None
) -> tuple[AsyncIterator[dict[str, str]], asyncio.Task[Any]]:
    """The resumed turn's events and its task, reserved and started; refusals
    (still waiting, busy, nothing to resume, not the plugin's) raise."""
    # deferred: conversation_turn and turn_engine import most services
    from precursor.backend.services import skills as skills_service
    from precursor.backend.services.conversation_turn import (
        ResumeConflict,
        check_resumable,
        resolve_turn_settings,
        resume_turn,
    )
    from precursor.backend.services.turn_engine import (
        apply_chat_system_prompt,
        build_chat_system_context,
    )

    # Checked before reserving too, so another plugin's call never holds the chat.
    async with SessionLocal() as session:
        await owned_chat(session, owner, chat_id)
    try:
        # Held from the check to the resumed turn, which takes it over.
        # Broadcast: as for ask_assistant, the caller's window has no copy of
        # this turn and must hear its events.
        with turn_lifecycle.reserved("chat", chat_id) as reservation, broadcast_events():
            async with SessionLocal() as session:
                chat = await owned_chat(session, owner, chat_id)
                decided = await check_resumable(session, "chat", chat_id)
                description = await skills_service.expand_references(
                    session, chat.description or ""
                )
                settings = await resolve_turn_settings(session, chat_id=chat_id)
                system_prompt = await build_chat_system_context(session, chat)
            # Started with nothing awaited before the return: a caller cancelled
            # in between would leave it running unwatched.
            events = resume_turn(
                "chat",
                chat_id,
                system_prompt=system_prompt,
                decided=decided,
                # As a headless turn: only the workspace tools of Precursor's own
                # server, and only the servers the plugin keeps.
                settings=replace(
                    settings,
                    restrict_precursor=True,
                    enabled_servers=[
                        name
                        for name in settings.enabled_servers
                        if servers is None or name in servers
                    ],
                ),
                finish_history=lambda history: apply_chat_system_prompt(
                    chat, history, description=description
                ),
                # Nobody is at the page to complete a sign-in.
                auth_wait_timeout=0.0,
            )
    except turn_lifecycle.TurnBusy as exc:
        raise PluginConversationError("That chat is already answering something.") from exc
    except ResumeConflict as exc:
        raise PluginConversationError(f"{exc}.") from exc
    assert reservation.task is not None  # resume_turn started and tracked it
    return events, reservation.task


async def _stop(task: asyncio.Task[Any]) -> None:
    task.cancel()
    with anyio.CancelScope(shield=True):
        await asyncio.wait({task}, timeout=10)


def _outcome(task: asyncio.Task[Any], heard: _Heard) -> AssistantAnswer:
    if task.cancelled():
        raise PluginConversationError("The turn was stopped.")
    # Checked even after a reply: a message steered into the turn can carry it
    # on past its first answer, and that continuation can fail.
    crash = task.exception()
    if heard.error or crash is not None:
        raise PluginConversationError(heard.error or str(crash) or "The turn failed.")
    if heard.reply is None and not heard.awaiting_approval:
        raise PluginConversationError("The turn ended without an answer.")
    return AssistantAnswer(heard.reply or "", heard.awaiting_approval)


async def resume_assistant(
    owner: str,
    chat_id: int,
    *,
    on_text: TextListener | None = None,
    timeout: float = 120,
    servers: Collection[str] | None = None,
) -> AssistantAnswer:
    """Run the rest of the turn parked in ``owner``'s chat once every call is answered.

    The decided calls run (an approved tool), the model reads the answers and
    goes on, all stored in the chat as the page's resume does. Like
    ``ask_assistant``'s turn, it is reserved and stoppable, ``on_text`` hears
    its text as it is written, ``servers`` keeps only those of the enabled
    tool servers, and it may stop on a new approval (``awaiting_approval``).
    It gets ``timeout`` seconds, then is stopped; cancelling the caller stops
    it too. Refused while a call still waits, while another turn runs there,
    or with nothing to resume. A stopped, timed-out or failed turn raises
    ``PluginConversationError`` with the reason.
    """
    if isinstance(servers, str):
        raise PluginConversationError("servers is a collection of server names, not one name.")
    heard = _Heard(on_text)
    task: asyncio.Task[Any] | None = None
    try:
        # Preparing counts too (the settings may fetch the model catalogue).
        # Cut short before the turn starts, it leaves nothing to stop.
        with anyio.move_on_after(timeout) as scope:
            events, task = await _start_resume(owner, chat_id, servers)
            async for evt in events:
                await heard.take(evt)
            await asyncio.wait({task})
    except BaseException:
        if task is not None:
            await _stop(task)
        raise
    if scope.cancelled_caught:
        if task is not None:
            await _stop(task)
        raise PluginConversationError("No answer in time: the turn was stopped.")
    assert task is not None
    return _outcome(task, heard)

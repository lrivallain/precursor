"""A topic or chat parked on an approval: what waits, the user's answer, the rest of the turn.

``ask_assistant`` runs a headless turn that may stop on a call needing the
user's approval (a gated tool call, or the model's own ``request_approval``).
These helpers let a plugin carry on without the page, as the user's request
through it: read what is asked, record the answer as the approval card does,
and run the rest of the turn headless, as ``ask_assistant`` runs a new one.
They take any topic or chat (a ``ConversationRef``), or a chat by its id.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal, cast

import anyio
from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.db import SessionLocal
from precursor.backend.models import Chat, Topic
from precursor.backend.models.tool_approval import (
    APPROVAL_KIND_INTENT,
    APPROVAL_PENDING,
    ToolApproval,
)
from precursor.backend.schemas.conversation_llm import ConversationLLMSelection
from precursor.backend.services import approvals as approval_service
from precursor.backend.services import turn_lifecycle
from precursor.backend.services.events import (
    broadcast_events,
    publish_approval_changed,
    publish_mcp_auth_required,
)
from precursor.backend.services.plugin_conversations import AssistantAnswer
from precursor.backend.services.plugin_targets import (
    Conversation,
    PluginConversationError,
    TurnKind,
    chat_id_alias,
    load_target,
    target_of,
    turn_model,
)
from precursor.backend.services.turn_engine import container_message_kwargs

if TYPE_CHECKING:
    from precursor.backend.services.conversation_turn import TurnSettings
    from precursor.backend.services.llm.base import ChatMessage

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


@chat_id_alias
async def pending_approvals(
    session: AsyncSession, owner: str, conversation: Conversation
) -> list[PendingApproval]:
    """The calls of a topic or chat waiting for the user, oldest first.

    ``owner`` names the plugin asking; any topic or chat may be read, not only
    the plugin's own chats.
    """
    await load_target(session, conversation)
    kind, container_id = target_of(conversation)
    rows = await approval_service.list_approvals(session, kind, container_id)
    return [_pending(r) for r in rows if r.status == APPROVAL_PENDING]


@chat_id_alias
async def decide_approval(
    session: AsyncSession,
    owner: str,
    conversation: Conversation,
    approval_id: int,
    *,
    approve: bool,
    feedback: str | None = None,
) -> int:
    """Answer one waiting call of a topic or chat, for this call only, as the
    approval card does; open views of it update. Returns how many still wait.

    ``feedback`` is the user's note, which the model reads with the answer.
    ``owner`` names the plugin that relays the user's answer (logged).
    """
    await load_target(session, conversation)
    kind, container_id = target_of(conversation)
    try:
        await approval_service.decide(
            session, kind, container_id, approval_id, approve=approve, feedback=feedback
        )
    except HTTPException as exc:
        already = exc.status_code == status.HTTP_409_CONFLICT
        raise PluginConversationError(
            "That approval was already answered."
            if already
            else f"No such approval in this {kind}."
        ) from exc
    logger.info(
        "Plugin %s %s approval %s in %s %s",
        owner,
        "approved" if approve else "denied",
        approval_id,
        kind,
        container_id,
    )
    # To every window, the caller's too: it has no copy of core's card to update.
    with broadcast_events():
        await publish_approval_changed(**container_message_kwargs(kind, container_id))
    counts = await approval_service.pending_counts(session, kind, [container_id])
    return counts.get(container_id, 0)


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
    conversation: Conversation,
    servers: Collection[str] | None,
    model: ConversationLLMSelection | Mapping[str, Any] | None,
) -> tuple[AsyncIterator[dict[str, str]], asyncio.Task[Any]]:
    """The resumed turn's events and its task, reserved and started; refusals
    (still waiting, busy, nothing to resume, no such conversation) raise."""
    # deferred: conversation_turn imports most services
    from precursor.backend.services.conversation_turn import ResumeConflict, check_resumable

    kind, container_id = target_of(conversation)
    # Checked before reserving too, so a bad call never holds the conversation.
    async with SessionLocal() as session:
        await load_target(session, conversation)
        selection = await turn_model(session, model)
    try:
        # Held from the check to the resumed turn, which takes it over.
        # Broadcast: as for ask_assistant, the caller's window has no copy of
        # this turn and must hear its events.
        with turn_lifecycle.reserved(kind, container_id) as reservation, broadcast_events():
            async with SessionLocal() as session:
                row = await load_target(session, conversation)
                decided = await check_resumable(session, kind, container_id)
                prepared = await _prepared(session, kind, row, decided, servers, selection)
            # Started with nothing awaited before the return: a caller cancelled
            # in between would leave it running unwatched.
            events = _resumed(kind, container_id, decided, prepared)
    except turn_lifecycle.TurnBusy as exc:
        raise PluginConversationError(f"That {kind} is already answering something.") from exc
    except ResumeConflict as exc:
        raise PluginConversationError(f"{exc}.") from exc
    assert reservation.task is not None  # resume_turn started and tracked it
    return events, reservation.task


@dataclass(frozen=True)
class _Prepared:
    system_prompt: str
    settings: TurnSettings
    finish_history: Callable[[list[ChatMessage]], list[ChatMessage]] | None


async def _prepared(
    session: AsyncSession,
    kind: TurnKind,
    row: Topic | Chat,
    decided: list[Any],
    servers: Collection[str] | None,
    selection: ConversationLLMSelection | None,
) -> _Prepared:
    """What a resumed turn runs with, read as the page's resume reads it."""
    # deferred: conversation_turn and turn_engine import most services
    from precursor.backend.services import skills as skills_service
    from precursor.backend.services.conversation_turn import resolve_turn_settings
    from precursor.backend.services.headless_tools import resumed_precursor_tools
    from precursor.backend.services.turn_engine import (
        apply_chat_system_prompt,
        build_chat_system_context,
        build_system_context,
    )

    settings = await resolve_turn_settings(
        session,
        topic_id=row.id if kind == "topic" else None,
        chat_id=row.id if kind == "chat" else None,
        selection=selection,
    )
    # As a headless turn: the tools of Precursor's own server the parked turn had
    # (never all of it), and only the servers the plugin keeps.
    settings = replace(
        settings,
        precursor_tools=await resumed_precursor_tools(session, row, decided),
        enabled_servers=[
            name for name in settings.enabled_servers if servers is None or name in servers
        ],
    )
    if isinstance(row, Topic):
        return _Prepared(await build_system_context(session, row), settings, None)
    chat = row
    description = await skills_service.expand_references(session, chat.description or "")
    return _Prepared(
        await build_chat_system_context(session, chat),
        settings,
        lambda history: apply_chat_system_prompt(chat, history, description=description),
    )


def _resumed(
    kind: TurnKind, container_id: int, decided: list[Any], prepared: _Prepared
) -> AsyncIterator[dict[str, str]]:
    from precursor.backend.services.conversation_turn import resume_turn  # deferred, as above

    return resume_turn(
        kind,
        container_id,
        system_prompt=prepared.system_prompt,
        decided=decided,
        settings=prepared.settings,
        finish_history=prepared.finish_history,
        # Nobody is at the page to complete a sign-in.
        auth_wait_timeout=0.0,
    )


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


@chat_id_alias
async def resume_assistant(
    owner: str,
    conversation: Conversation,
    *,
    on_text: TextListener | None = None,
    timeout: float = 120,
    servers: Collection[str] | None = None,
    model: ConversationLLMSelection | Mapping[str, Any] | None = None,
) -> AssistantAnswer:
    """Run the rest of the turn parked in a topic or chat once every call is answered.

    The decided calls run (an approved tool), the model reads the answers and
    goes on, all stored in the conversation as the page's resume does. Like
    ``ask_assistant``'s turn, it is reserved and stoppable, ``on_text`` hears
    its text as it is written, ``servers`` keeps only those of the enabled
    tool servers, ``model`` is a model for this turn only, and it may stop on a
    new approval (``awaiting_approval``). ``owner`` names the plugin asking.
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
            events, task = await _start_resume(conversation, servers, model)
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

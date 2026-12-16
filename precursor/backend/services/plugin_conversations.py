"""Conversations a plugin can own, read, search and start (``plugin_api``).

A plugin that talks to the user outside the regular chat view (a voice
assistant, say) still wants its exchanges to be ordinary conversations: listed
in the sidebar, searchable by IQ, exported with the rest. These helpers give it
that without reaching into the models: one chat per plugin key, kept by id in
an ``AppSetting``, the assistant's turns in any topic or chat (its lines are
``plugin_lines``'), the user's recent work and IQ search for context, and
sub-session spawning to hand a subject over to a topic, chat or agent of its
own.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass
from typing import Any, Literal
from uuid import uuid4

import anyio
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.db import SessionLocal
from precursor.backend.models import Chat, Topic
from precursor.backend.schemas.conversation_llm import ConversationLLMSelection
from precursor.backend.services.app_settings import _get_db_value
from precursor.backend.services.events import broadcast_events, publish_chat_changed
from precursor.backend.services.loop_lock import LoopLock
from precursor.backend.services.plugin_lines import check_message_kind, recent_lines
from precursor.backend.services.plugin_targets import (
    ChatLine,
    Conversation,
    ConversationKind,
    ConversationRef,
    PluginConversationError,
    TurnKind,
    chat_id_alias,
    conversation_ref,
    load_target,
    target_of,
    turn_model,
)
from precursor.backend.services.setting_rows import store_setting
from precursor.backend.services.slugs import allocate_unique_slug
from precursor.backend.services.turn_lifecycle import TurnBusy, TurnStopped

# Two first calls at once (two voice sockets opening together) would both
# create a chat and race on the setting row.
_ENSURE_LOCK = LoopLock()


def ensured_chat_key(owner: str) -> str:
    return f"plugin_chat:{owner}"


async def ensure_chat(
    session: AsyncSession, owner: str, *, title: str, system_prompt: str | None = None
) -> ConversationRef:
    """The chat ``owner`` keeps, created on first use or after a delete or archive.

    ``system_prompt``, when given, is re-applied on every call (as the chat's
    description, used as its system prompt), so a plugin upgrade reaches
    existing installs. Commits ``session`` when it creates or updates the
    chat, so call it with nothing else pending.
    """
    async with _ENSURE_LOCK:
        # Kept by public id: SQLite reuses a deleted row's integer id, which
        # would make the plugin adopt an unrelated chat created since.
        public_id = await _get_db_value(session, ensured_chat_key(owner))
        chat = (
            await session.scalar(select(Chat).where(Chat.public_id == public_id))
            if isinstance(public_id, str)
            else None
        )
        if chat is None or chat.archived_at is not None:
            chat = Chat(title=title, slug=await allocate_unique_slug(session, uuid4().hex, Chat))
            session.add(chat)
            await session.flush()
            await store_setting(session, ensured_chat_key(owner), chat.public_id)
        if system_prompt is not None and (
            chat.description != system_prompt or not chat.description_as_system_prompt
        ):
            chat.description = system_prompt
            chat.description_as_system_prompt = True
        if session.new or session.dirty:
            await session.commit()
            await publish_chat_changed(chat.id)
    return conversation_ref("chat", chat)


async def recent_conversations(
    session: AsyncSession, limit: int = 10, *, exclude_chat_id: int | None = None
) -> list[ConversationRef]:
    """The topics and chats updated last (renamed, re-described, ...), most recent first.

    Workflow step chats are internal and left out, as in the chat list.
    """
    limit = max(1, limit)
    topics = await session.execute(
        select(Topic)
        .where(Topic.archived_at.is_(None))
        .order_by(Topic.updated_at.desc())
        .limit(limit)
    )
    chat_query = select(Chat).where(
        Chat.archived_at.is_(None), Chat.step_id.is_(None), Chat.step_plan_id.is_(None)
    )
    if exclude_chat_id is not None:
        chat_query = chat_query.where(Chat.id != exclude_chat_id)
    chats = await session.execute(chat_query.order_by(Chat.updated_at.desc()).limit(limit))
    rows: list[tuple[ConversationKind, Topic | Chat]] = [
        *(("topic", t) for t in topics.scalars()),
        *(("chat", c) for c in chats.scalars()),
    ]
    # SQLite hands back naive datetimes, rows created in this session aware ones.
    rows.sort(key=lambda kr: kr[1].updated_at.replace(tzinfo=None), reverse=True)
    return [conversation_ref(kind, row) for kind, row in rows[:limit]]


async def search_content(query: str, limit: int = 8) -> str:
    """IQ's grounding text for ``query`` (cited excerpts), ``""`` when nothing matches."""
    from precursor.backend.services.iq.retrieve import retrieve

    if not query.strip():
        return ""
    found = await retrieve(query, limit=limit)
    # With no hits, IQ still writes a "nothing matched" note: not grounding.
    return found.markdown if found.hits else ""


async def start_conversation(
    session: AsyncSession, kind: ConversationKind, prompt: str, *, title: str | None = None
) -> ConversationRef:
    """Create a topic, chat or agent and start its first turn on ``prompt``.

    Runs as a sub-session with no parent: when the app's run limit is full,
    the conversation is created and its turn queued rather than refused.
    """
    from precursor.backend.services.sub_sessions.common import SubSessionError
    from precursor.backend.services.sub_sessions.spawn import spawn

    try:
        conv, _ = await spawn(session, kind=kind, prompt=prompt, title=title, notify_parent=False)
    except SubSessionError as exc:  # also Agents mode off, an unknown role
        raise PluginConversationError(str(exc)) from exc
    return ConversationRef(
        kind=conv.kind, id=conv.id, public_id=conv.public_id, title=conv.title, url=conv.url
    )


@dataclass(frozen=True)
class SearchHit:
    """One IQ match: what it is, where it was found, and a link to it."""

    source_kind: str
    title: str
    excerpt: str
    url: str | None


async def search_hits(query: str, limit: int = 8) -> list[SearchHit]:
    """IQ's matches for ``query``, best first (empty for a blank query)."""
    from precursor.backend.services.iq.retrieve import retrieve

    if not query.strip():
        return []
    found = await retrieve(query, limit=max(1, limit))
    return [
        SearchHit(source_kind=h.source_kind, title=h.title, excerpt=h.excerpt, url=h.url)
        for h in found.hits
    ]


async def find_conversation(session: AsyncSession, public_id: str) -> ConversationRef | None:
    """The topic, chat or agent ``public_id`` names, or ``None``."""
    from precursor.backend.services.sub_sessions.common import load

    conv = await load(session, public_id)
    if conv is None:
        return None
    return ConversationRef(conv.kind, conv.id, conv.public_id, conv.title, conv.url)


async def read_conversation(
    session: AsyncSession, public_id: str, limit: int = 20
) -> list[ChatLine]:
    """The last user and assistant lines of a topic, chat or agent, oldest first."""
    from precursor.backend.services.sub_sessions.common import latest_agent_entries, load

    conv = await load(session, public_id)
    if conv is None:
        raise PluginConversationError(f"No topic, chat or agent with id {public_id!r}.")
    if conv.kind != "agent":
        return await recent_lines(session, conv.kind, conv.id, limit)
    entries = await latest_agent_entries(session, conv.id, max(1, limit))
    pairs = [(e["role"], e["content"]) for e in entries[-max(1, limit) :]]
    return [
        ChatLine(role="user" if role == "user" else "assistant", content=content)
        for role, content in pairs
        if content
    ]


#: Another starter may take the conversation between "free" and our start: try again.
_BUSY_ATTEMPTS = 3


async def _free_by(
    kind: TurnKind, container_id: int, deadline: float, *, approvals_wait: bool
) -> bool:
    """Wait for the conversation to be free until ``deadline`` (``anyio.current_time``).

    False when it is still busy then. Only the wait is bounded: what the caller
    starts once it is free is not cut short half-way.
    """
    from precursor.backend.services import conversation_idle  # deferred: imports approvals

    if not await conversation_idle.busy(kind, container_id, approvals_wait=approvals_wait):
        return True
    with anyio.move_on_after(max(0.0, deadline - anyio.current_time())) as scope:
        await conversation_idle.wait_until_free(kind, container_id, approvals_wait=approvals_wait)
    return not scope.cancelled_caught


async def send_to_conversation(
    session: AsyncSession, public_id: str, message: str, *, wait: float = 120
) -> ConversationRef:
    """Send ``message`` to an existing topic, chat or agent as a new turn.

    A topic or chat busy with a turn, or waiting on an approval, is waited for
    (up to ``wait`` seconds). An agent at work, a full sub-session run limit, a
    conversation still busy after ``wait`` and an unknown id raise
    ``PluginConversationError``.
    """
    # deferred: sub_sessions imports most services
    from precursor.backend.services.sub_sessions.common import SubSessionError, load
    from precursor.backend.services.sub_sessions.spawn import send

    conv = await load(session, public_id)
    if conv is None:
        raise PluginConversationError(f"No topic, chat or agent with id {public_id!r}.")
    kind: Literal["topic", "chat"] | None = (
        "topic" if conv.kind == "topic" else "chat" if conv.kind == "chat" else None
    )
    deadline = anyio.current_time() + wait
    for attempt in range(_BUSY_ATTEMPTS):
        if kind is not None and not await _free_by(kind, conv.id, deadline, approvals_wait=True):
            raise PluginConversationError(f"{conv.kind} {public_id!r} is still busy.")
        try:
            await send(session, public_id, message, notify=False, queue=False)
            break
        except SubSessionError as exc:
            if kind is None or not str(exc).startswith("busy:") or attempt == _BUSY_ATTEMPTS - 1:
                raise PluginConversationError(str(exc)) from exc
    return ConversationRef(conv.kind, conv.id, conv.public_id, conv.title, conv.url)


@dataclass(frozen=True)
class AssistantAnswer:
    """What Precursor's assistant replied, and whether an action awaits approval."""

    reply: str
    awaiting_approval: bool


@chat_id_alias
async def ask_assistant(
    conversation: Conversation,
    prompt: str,
    *,
    timeout: float = 120,
    wait: float = 120,
    kind: str | None = None,
    on_text: Callable[[str], Awaitable[None]] | None = None,
    servers: Collection[str] | None = None,
    model_prompt: str | None = None,
    model: ConversationLLMSelection | Mapping[str, Any] | None = None,
) -> AssistantAnswer:
    """Run one turn of Precursor's assistant in a topic or chat, with the user's tools.

    ``conversation`` is any topic or chat (a ``ConversationRef``), or a chat by
    its id. The turn is a regular headless one (``turn.run_topic_turn`` or
    ``run_chat_turn``): the prompt and the reply are stored there, with its
    history, its instructions and the user's MCP servers, and a tool that
    needs approval parks the turn there (``awaiting_approval``) for the user to
    answer (in the app, or through ``decide_approval``). Someone is there to
    answer: a call parked in a topic has no unattended deadline. A turn already
    running there is waited for, up to ``wait`` seconds (a parked approval is
    not: the new turn moves on from it). The turn itself gets ``timeout``
    seconds; past that it is stopped, its prompt stays without a reply, and
    this raises.

    ``kind`` marks the stored prompt as the plugin's (``"jarvis.delegated"``),
    as ``append_message``'s does, so the view doesn't show a request the
    plugin wrote as one the user typed. The model still reads it as a user
    turn.

    ``on_text`` (an async callable) hears the reply's text as the model
    writes it, every round's (a voice plugin reads it out sentence by sentence);
    the full reply is still returned. The text is raw: markdown, canvas fences
    and the trailing ``suggest`` block the returned reply drops. The listener runs
    inside the turn: it must return quickly (queue the text, hand work to a
    task), or it stalls the turn and eats into ``timeout``. One that raises is
    logged and told nothing more. ``servers`` keeps only these of the user's
    enabled tool servers for the turn (names as ``tool_servers`` gives them; it
    never enables one), so a turn doesn't wait for servers it won't need.
    ``model_prompt`` is what the model reads for this turn instead of
    ``prompt`` (extra instructions, say); ``prompt`` is what is kept.

    ``model`` runs this turn only on another model, in the shape a
    conversation stores its own (``ConversationLLMSelection``, or a mapping of
    its fields: ``provider`` and ``model``, or a preset ``category``, and
    ``reasoning_effort``); the conversation keeps its model.
    """
    # deferred: turn imports most services
    from precursor.backend.services import turn

    if kind is not None:
        check_message_kind(kind)
    if isinstance(servers, str):
        raise PluginConversationError("servers is a collection of server names, not one name.")
    target, container_id = target_of(conversation)
    async with SessionLocal() as session:
        await load_target(session, conversation)
        selection = await turn_model(session, model)
    options = turn.TurnOptions(
        on_text,
        frozenset(servers) if servers is not None else None,
        selection,
        attended=True,
        # Checked again when the turn loads it: SQLite may reuse a row's id
        # while a busy conversation is waited for.
        public_id=conversation.public_id if isinstance(conversation, ConversationRef) else None,
    )
    run = turn.run_topic_turn if target == "topic" else turn.run_chat_turn
    deadline = anyio.current_time() + wait
    try:
        for attempt in range(_BUSY_ATTEMPTS):
            if not await _free_by(target, container_id, deadline, approvals_wait=False):
                raise PluginConversationError(f"That {target} is still answering something.")
            try:
                # Not fail_after: a TimeoutError of the turn's own (a tool's) is its
                # failure. Broadcast: a plugin route's caller window has no optimistic
                # copy of this turn, so it must hear its message and approval events.
                with anyio.move_on_after(timeout) as scope, broadcast_events():
                    result = await run(
                        container_id,
                        prompt,
                        message_kind=kind,
                        llm_prompt=model_prompt,
                        options=options,
                    )
                if scope.cancelled_caught:
                    raise PluginConversationError("No answer in time: the turn was stopped.")
                break
            except TurnBusy:
                if attempt == _BUSY_ATTEMPTS - 1:
                    raise
    except TurnBusy as exc:
        raise PluginConversationError(f"That {target} is already answering something.") from exc
    except TurnStopped as exc:
        raise PluginConversationError("The turn was stopped.") from exc
    if result.user_message_id is None:  # deleted (or replaced) meanwhile: nothing stored
        raise PluginConversationError(f"{target} not found")
    return AssistantAnswer(result.reply or "", result.awaiting_approval)

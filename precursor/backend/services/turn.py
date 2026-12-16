"""Run a single conversational turn outside the HTTP/SSE path.

The chat router streams turns to the browser over SSE. Scheduled topics need
the *same* generation logic (system context, history hydration, MCP tool loop,
message persistence) but driven by the background scheduler instead of a request.

Rather than duplicate that logic, this reuses the shared pieces: the turn is
prepared by :mod:`precursor.backend.services.conversation_turn`, and
:func:`~precursor.backend.services.turn_engine.run_tool_loop` drives the provider
+ MCP tool loop. This module only skips the streaming: it stores each round with
the same persistence helpers the SSE consumer uses and emits the same
``stream.started`` / ``stream.ended`` / ``message.changed`` events, so the UI
lights up exactly as it does for a manual chat.
"""

from __future__ import annotations

import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Collection
from dataclasses import dataclass

import anyio
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.db import SessionLocal
from precursor.backend.models import Chat, Message, MessageRole, Topic
from precursor.backend.schemas.conversation_llm import ConversationLLMSelection
from precursor.backend.services import approvals as approval_service
from precursor.backend.services import skills as skills_service
from precursor.backend.services import turn_lifecycle, wakeup_tools
from precursor.backend.services.conversation_turn import (
    clear_container_messages,
    persist_user_message,
    resolve_turn_settings,
    snapshot_history,
)
from precursor.backend.services.events import (
    publish_approval_changed,
    publish_stream_ended,
    publish_stream_ended_chat,
    publish_stream_started,
    publish_stream_started_chat,
)
from precursor.backend.services.mcp.client import get_mcp_client_manager
from precursor.backend.services.mcp.server import TOOL_SECTIONS
from precursor.backend.services.sub_sessions import status as sub_session_status
from precursor.backend.services.turn_engine import (
    ApprovalsRequested,
    AssistantFinalTurn,
    AssistantTextDelta,
    AssistantToolCallsTurn,
    ContainerKind,
    RoundCapReached,
    ToolAuthRequired,
    ToolResultTurn,
    apply_chat_system_prompt,
    build_chat_system_context,
    build_system_context,
    container_message_kwargs,
    persist_final_turn,
    persist_tool_calls_turn,
    persist_tool_result,
    publish_container_changed,
    run_tool_loop,
)
from precursor.backend.services.unattended_approvals import announce_parked
from precursor.backend.services.workspaces import HEADLESS_PRECURSOR_TOOLS

SKILL_READ_TOOLS = frozenset({"list_skills", "get_skill"})
SESSION_TOOLS = frozenset(name for name, section in TOOL_SECTIONS.items() if section == "sessions")

logger = logging.getLogger(__name__)

#: Hears a headless turn's assistant text as the model writes it.
TextListener = Callable[[str], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class TurnOptions:
    """What a caller adds to a headless turn: ``on_text`` hears the assistant's
    text as it streams (every round's, tool rounds included); ``servers`` keeps
    only those of the enabled tool servers (it never adds one); ``selection`` is
    the model of this turn only (the conversation keeps its own). ``attended``:
    someone is there to answer, so in a topic too a parked call waits for them
    (no unattended deadline) and a new turn moves on from one left parked, as a
    chat's turns always do. ``public_id``: the turn runs only if the
    conversation still has it (an id SQLite reused since names another one)."""

    on_text: TextListener | None = None
    servers: frozenset[str] | None = None
    selection: ConversationLLMSelection | None = None
    attended: bool = False
    public_id: str | None = None


_NO_OPTIONS = TurnOptions()


@dataclass(slots=True)
class TurnResult:
    """What a headless turn left behind, for callers that act on the reply."""

    user_message_id: int | None = None
    reply: str | None = None
    reply_message_id: int | None = None
    awaiting_approval: bool = False


async def run_topic_turn(
    topic_id: int,
    prompt: str,
    *,
    clear_context: bool = False,
    llm_prompt: str | None = None,
    message_kind: str | None = None,
    options: TurnOptions = _NO_OPTIONS,
) -> TurnResult:
    """Persist ``prompt`` as a user turn and generate the assistant reply.

    When ``clear_context`` is set, the topic's prior messages are deleted first
    so the run starts from a clean slate. Runs the full MCP tool loop. Raises on
    provider failure so the caller (the scheduler) can record the error;
    partial messages already persisted stay.

    ``llm_prompt`` lets a skill invocation persist the literal slash command as
    the user turn while sending the expanded instructions to the LLM for this
    turn only (the same ``prompt_override`` patch the stream routers apply, via
    :func:`~precursor.backend.services.conversation_turn.snapshot_history`).

    The turn reserves the topic and runs as its tracked turn (``run_tracked``):
    ``TurnBusy`` if another one runs there, ``TurnStopped`` if the user stops it.
    """
    return await turn_lifecycle.run_tracked(
        "topic",
        topic_id,
        run_container_turn,
        "topic",
        topic_id,
        prompt,
        clear_context=clear_context,
        llm_prompt=llm_prompt,
        message_kind=message_kind,
        options=options,
    )


async def run_chat_turn(
    chat_id: int,
    prompt: str,
    *,
    llm_prompt: str | None = None,
    message_kind: str | None = None,
    options: TurnOptions = _NO_OPTIONS,
) -> TurnResult:
    """The same headless turn for a chat (a step's or a plan's discussion)."""
    return await turn_lifecycle.run_tracked(
        "chat",
        chat_id,
        run_container_turn,
        "chat",
        chat_id,
        prompt,
        llm_prompt=llm_prompt,
        message_kind=message_kind,
        options=options,
    )


async def run_container_turn(
    kind: ContainerKind,
    container_id: int,
    prompt: str,
    *,
    clear_context: bool = False,
    llm_prompt: str | None = None,
    message_kind: str | None = None,
    sub_session: bool = False,
    user_message_id: int | None = None,
    options: TurnOptions = _NO_OPTIONS,
) -> TurnResult:
    """One headless turn. ``sub_session`` marks a turn the sub-session runner
    started (a child's, or a parent's hand-back): only those may delegate.
    ``user_message_id`` runs it from that stored user message (``prompt`` unused)."""
    if kind == "topic":
        await publish_stream_started(container_id)
    else:
        await publish_stream_started_chat(container_id)
    try:
        return await _run(
            kind,
            container_id,
            prompt,
            options=options,
            clear_context=clear_context,
            llm_prompt=llm_prompt,
            message_kind=message_kind,
            sub_session=sub_session,
            user_message_id=user_message_id,
        )
    finally:
        if kind == "topic":
            await publish_stream_ended(container_id)
        else:
            await publish_stream_ended_chat(container_id)


def _kept(enabled: list[str], servers: Collection[str] | None) -> list[str]:
    """The enabled tool servers a turn uses: all, or those of ``servers``."""
    return enabled if servers is None else [name for name in enabled if name in servers]


async def _heard[E](on_text: TextListener | None, events: AsyncIterator[E]) -> AsyncIterator[E]:
    """``events``, with each text delta told to ``on_text`` first. A listener's
    failure is its own: logged once, it is told nothing more, and the turn goes on."""
    async for ev in events:
        if on_text is not None and isinstance(ev, AssistantTextDelta):
            try:
                await on_text(ev.content)
            except Exception:
                logger.exception("Headless run: a text listener failed; it hears no more")
                on_text = None
        yield ev


async def _headless_precursor_tools(
    session: AsyncSession, container: Topic | Chat, *, sub_session: bool = False
) -> frozenset[str]:
    """The tools of Precursor's own MCP server a programmatically-driven turn keeps.

    Never the whole server: a scheduler or ``post_message`` turn that could call
    ``post_message`` would recurse. The workspace file tools and the canvas
    tools stay (``HEADLESS_PRECURSOR_TOOLS``): they only touch files, so every
    headless turn may draw or update its conversation's canvases (#669). A turn
    the sub-session runner started
    keeps the sub-session tools when its conversation is a child under the
    depth limit, or a parent handed back its children's results: delegation is
    bounded by its own limits (``services/sub_sessions``). Scheduled, wakeup
    and ``post_message`` turns never get them.
    """
    allowed = HEADLESS_PRECURSOR_TOOLS
    if isinstance(container, Chat) and (container.step_id or container.step_plan_id):
        # A step draft must be able to load the skill its step names.
        allowed |= SKILL_READ_TOOLS
    if sub_session and await sub_session_status.may_drive(session, container.public_id):
        allowed |= SESSION_TOOLS
    return allowed


async def _user_turn(
    session: AsyncSession,
    kind: ContainerKind,
    container_id: int,
    prompt: str,
    message_kind: str | None,
    user_message_id: int | None,
    attended: bool,
) -> Message | None:
    """The user message this turn answers: the stored one, or ``prompt`` saved now."""
    if user_message_id is not None:
        stored = await session.get(Message, user_message_id)
        column = "topic_id" if kind == "topic" else "chat_id"
        if (
            stored is None
            or stored.role != MessageRole.USER
            or getattr(stored, column) != container_id
        ):
            logger.warning(
                "Headless run: message %s is not a user turn of %s %s",
                user_message_id,
                kind,
                container_id,
            )
            return None
        return stored

    # A chat (or an attended topic) left parked on an approval is moved on from:
    # settle its open approvals so their "not run" rows land before the new prompt.
    moves_on = kind == "chat" or attended
    if moves_on and await approval_service.abandon_open(session, kind, container_id):
        await publish_approval_changed(**container_message_kwargs(kind, container_id))

    # Persist the prompt as the user turn so the transcript and the unread
    # badge behave like a normal conversation.
    return await persist_user_message(
        session, kind, container_id, prompt, message_kind=message_kind
    )


async def _run(
    kind: ContainerKind,
    container_id: int,
    prompt: str,
    *,
    options: TurnOptions,
    clear_context: bool = False,
    llm_prompt: str | None = None,
    message_kind: str | None = None,
    sub_session: bool = False,
    user_message_id: int | None = None,
) -> TurnResult:
    manager = get_mcp_client_manager()
    result = TurnResult()
    topic_id = container_id if kind == "topic" else None

    async with SessionLocal() as session:
        container: Topic | Chat | None
        if kind == "topic":
            container = await session.get(Topic, container_id)
        else:
            container = await session.get(Chat, container_id)
        if container is None or options.public_id not in (None, container.public_id):
            logger.warning("Headless run for missing %s %s", kind, container_id)
            return result

        # Optionally wipe prior turns so each run is independent of history.
        if clear_context:
            await clear_container_messages(session, kind, container_id)

        user_msg = await _user_turn(
            session, kind, container_id, prompt, message_kind, user_message_id, options.attended
        )
        if user_msg is None:
            return result
        result.user_message_id = user_msg.id

        if isinstance(container, Chat):
            system_prompt = await build_chat_system_context(session, container)
            history = await snapshot_history(
                session, kind, container_id, prompt_override=llm_prompt
            )
            history = apply_chat_system_prompt(
                container,
                history,
                description=await skills_service.expand_references(
                    session, container.description or ""
                ),
            )
            settings = await resolve_turn_settings(
                session, chat_id=container_id, selection=options.selection
            )
        else:
            system_prompt = await build_system_context(session, container)
            history = await snapshot_history(
                session, kind, container_id, prompt_override=llm_prompt
            )
            settings = await resolve_turn_settings(
                session, topic_id=container_id, selection=options.selection
            )
        allowed = await _headless_precursor_tools(session, container, sub_session=sub_session)

    async with manager.acquired(
        _kept(settings.enabled_servers, options.servers),
        github_token=settings.github_token,
        advertise_cached=True,
    ) as active:
        active.restrict_server_tools("precursor", allowed)
        for server_name, err in active.unavailable:
            logger.warning("Headless run: MCP server %s unavailable: %s", server_name, err)

        turn_started = time.monotonic()
        last_assistant_id: int | None = None
        async for ev in _heard(
            options.on_text,
            run_tool_loop(
                active=active,
                provider=settings.provider,
                model=settings.model,
                reasoning_effort=settings.reasoning_effort,
                system_prompt=system_prompt,
                history=history,
                max_tool_rounds=settings.max_tool_rounds,
                max_input_tokens=settings.max_input_tokens,
                max_tool_result_tokens=settings.max_tool_result_tokens,
                # Unattended: nobody is watching to complete a browser sign-in, so a
                # tool that needs one raises the app-global banner and fails fast
                # rather than parking the run for the full interactive window.
                auth_wait_timeout=0.0,
                gate=settings.gate,
                caller=(kind, container_id),
                tool_policy=settings.tool_policy,
                # A woken-up turn can pause itself again while it still waits.
                **wakeup_tools.loop_kwargs(kind, container_id),
            ),
        ):
            if isinstance(ev, AssistantTextDelta):
                # Headless runs persist whole turns (a caller may hear them: _heard).
                continue

            if isinstance(ev, ToolAuthRequired):
                from precursor.backend.services.events import publish_mcp_auth_required

                logger.warning("Headless run: %s needs a sign-in for %s", ev.server, ev.tool)
                await publish_mcp_auth_required(ev.server, ev.message, topic_id=topic_id)
                continue

            # Stored exactly as a streamed turn stores them (clean text + chips,
            # model, elapsed time, and a usage-ledger row per metered round).
            if isinstance(ev, AssistantFinalTurn):
                elapsed_ms = int((time.monotonic() - turn_started) * 1000)
                answer = await persist_final_turn(
                    kind, container_id, ev, model=ev.model or settings.model, elapsed_ms=elapsed_ms
                )
                result.reply, result.reply_message_id = answer.text, answer.message_id
                return result

            if isinstance(ev, AssistantToolCallsTurn):
                last_assistant_id, _ = await persist_tool_calls_turn(
                    kind, container_id, ev, model=ev.model or settings.model
                )

            elif isinstance(ev, ApprovalsRequested):
                # Nobody is watching, so park: the cards (and the sidebar badge)
                # wait for the user, who resumes the turn from the conversation.
                async with SessionLocal() as ws:
                    rows = await approval_service.record_pending(
                        ws, kind, container_id, last_assistant_id, ev.items
                    )
                    parked_ids = [r.id for r in rows]
                result.awaiting_approval = True
                if kind == "topic" and not options.attended:
                    # Starts the auto-deny clock and notifies the windows.
                    await announce_parked(container_id, parked_ids)
                else:
                    await publish_approval_changed(**container_message_kwargs(kind, container_id))
                return result

            elif isinstance(ev, ToolResultTurn):
                await persist_tool_result(kind, container_id, ev)

            elif isinstance(ev, RoundCapReached):
                # Exhausted the tool-round budget without a final answer. This
                # stays the unattended turn's own assistant note; the stream
                # records an "Error: …" system row instead.
                async with SessionLocal() as ws:
                    ws.add(
                        Message(
                            role=MessageRole.ASSISTANT,
                            content=f"(Stopped after {ev.max_tool_rounds} tool rounds.)",
                            **container_message_kwargs(kind, container_id),
                        )
                    )
                    await ws.commit()
                await publish_container_changed(kind, container_id)
    return result


__all__ = [
    "TurnOptions",
    "TurnResult",
    "run_chat_turn",
    "run_topic_turn",
    "run_topic_turn_with_timeout",
]


async def run_topic_turn_with_timeout(
    topic_id: int, prompt: str, timeout: float, *, clear_context: bool = False
) -> TurnResult:
    # Use anyio's cancel scope rather than asyncio.timeout: the MCP client
    # sessions opened inside run_topic_turn rely on anyio task groups, and an
    # asyncio.timeout cancel scope wrapped around them raises spurious
    # "unhandled errors in a TaskGroup" on exit. anyio.fail_after composes
    # correctly and raises TimeoutError.
    with anyio.fail_after(timeout):
        return await run_topic_turn(topic_id, prompt, clear_context=clear_context)

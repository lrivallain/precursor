"""Chat router — list messages, post a new turn, stream the assistant reply over SSE."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from precursor.backend.db import get_session
from precursor.backend.lookups import get_or_404
from precursor.backend.models import Message, Topic
from precursor.backend.routers.deps import (
    get_topic_or_404,
    require_local,
    turn_refusals,
    turn_slot,
)
from precursor.backend.schemas import (
    ChatRequest,
    CompactRequest,
    ContextEstimateRead,
    HeadlessPost,
    HeadlessReply,
    MessageRead,
    MessageUpdate,
    RewindRequest,
    RewindResult,
    SteerRead,
    SteerRequest,
    StoppedTurn,
    TurnIndexRead,
)
from precursor.backend.services import turn_lifecycle
from precursor.backend.services.app_settings import resolve_scheduled_run_timeout_seconds
from precursor.backend.services.artifacts import workspace_turn_context
from precursor.backend.services.compaction import (
    CompactionError,
    ContextEstimate,
    compact_container,
    estimate_context,
)
from precursor.backend.services.conversation_turn import (
    TurnIndexEntry,
    clear_container_messages,
    delete_container_message,
    edit_container_message,
    list_container_messages,
    list_container_turns,
    persist_user_turn,
    resolve_turn_settings,
    rewind_container,
    save_stopped_container_turn,
    snapshot_history,
    stream_turn,
    user_echo,
)
from precursor.backend.services.turn import run_topic_turn_with_timeout
from precursor.backend.services.turn_engine import build_system_context
from precursor.backend.services.turn_lifecycle import cancel_running_turns
from precursor.backend.services.turn_steering import enqueue as enqueue_steer

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/topics/{topic_id}/messages", tags=["chat"])


@router.get("", response_model=list[MessageRead], dependencies=[Depends(get_topic_or_404)])
async def list_messages(
    topic_id: int,
    limit: int | None = None,
    before_id: int | None = None,
    session: AsyncSession = Depends(get_session),
) -> list[Message]:
    """List a topic's transcript, optionally as a cursor-paginated window.

    With no ``limit``/``before_id`` the full transcript is returned in
    chronological order (the historical behaviour). When ``limit`` is given the
    most recent ``limit`` messages are returned; pass the oldest loaded id as
    ``before_id`` to page further back. Either way the slice comes back oldest
    first so the client can append it in render order.
    """
    return await list_container_messages(
        session, "topic", topic_id, limit=limit, before_id=before_id
    )


@router.delete("", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(get_topic_or_404)])
async def clear_messages(
    topic_id: int,
    session: AsyncSession = Depends(get_session),
) -> None:
    """Wipe the chat transcript for a topic. Topic + GitHub link are kept."""
    # A reply still generating would otherwise land after the wipe.
    await cancel_running_turns("topic", topic_id)
    await clear_container_messages(session, "topic", topic_id)


@router.delete("/{message_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_message(
    topic_id: int,
    message_id: int,
    session: AsyncSession = Depends(get_session),
) -> None:
    """Hard-delete a single message. Attachments cascade with the row."""
    await delete_container_message(session, "topic", topic_id, message_id)


@router.patch("/{message_id}", response_model=MessageRead)
async def edit_message(
    topic_id: int,
    message_id: int,
    payload: MessageUpdate,
    session: AsyncSession = Depends(get_session),
) -> Message:
    """Edit an assistant reply in place; the model's original is kept to restore."""
    return await edit_container_message(session, "topic", topic_id, message_id, payload.content)


@router.get("/turns", response_model=list[TurnIndexRead], dependencies=[Depends(get_topic_or_404)])
async def list_turns(
    topic_id: int,
    session: AsyncSession = Depends(get_session),
) -> list[TurnIndexEntry]:
    """The topic's turn index (one entry per prompt) for the transcript timeline."""
    return await list_container_turns(session, "topic", topic_id)


@router.post("/rewind", response_model=RewindResult, dependencies=[Depends(get_topic_or_404)])
async def rewind_messages(
    topic_id: int,
    payload: RewindRequest,
    session: AsyncSession = Depends(get_session),
) -> RewindResult:
    """Rewind the topic: delete the turn opened by ``from_message_id`` and everything after."""
    deleted = await rewind_container(
        session, "topic", topic_id, payload.from_message_id, payload.through_message_id
    )
    return RewindResult(deleted=deleted)


@router.post(
    "/compact",
    response_model=MessageRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(get_topic_or_404)],
)
async def compact_messages(
    topic_id: int,
    payload: CompactRequest,
    session: AsyncSession = Depends(get_session),
) -> Message:
    """Summarise the topic so far into a compaction marker (see services/compaction)."""
    try:
        return await compact_container(
            session, "topic", topic_id, instructions=payload.instructions
        )
    except CompactionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@router.get(
    "/context", response_model=ContextEstimateRead, dependencies=[Depends(get_topic_or_404)]
)
async def context_estimate(
    topic_id: int,
    session: AsyncSession = Depends(get_session),
) -> ContextEstimate:
    """Estimated tokens of history the next turn sends to the model."""
    return await estimate_context(session, "topic", topic_id)


@router.post(
    "/stop", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(get_topic_or_404)]
)
async def stop_turn(topic_id: int) -> None:
    """Stop the turn generating in this topic.

    A turn runs on when its stream's client goes away (a reload must not lose
    it), so stopping one is this explicit request rather than a disconnect.
    """
    await cancel_running_turns("topic", topic_id)


@router.post("/steer", response_model=SteerRead, dependencies=[Depends(get_topic_or_404)])
async def steer_turn(topic_id: int, payload: SteerRequest) -> SteerRead:
    """Hand a message to the turn running in this topic, at its next model round."""
    item = enqueue_steer("topic", topic_id, payload.turn_id, payload.content)
    return SteerRead(queued=item is not None, steer_id=item.id if item else None)


@router.post("/stopped", response_model=list[MessageRead])
async def save_stopped_turn(
    topic_id: int,
    payload: StoppedTurn,
    session: AsyncSession = Depends(get_session),
) -> list[Message]:
    """Persist the partial reply and the in-flight tool calls when the user stops."""
    if await session.get(Topic, topic_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Topic not found")
    # The turn itself must be gone before its partial reply is saved.
    await cancel_running_turns("topic", topic_id)
    return await save_stopped_container_turn(
        session, "topic", topic_id, payload.content, payload.tool_call_ids, payload.reasoning
    )


@router.post("/stream")
async def stream_chat(
    topic_id: int,
    payload: ChatRequest,
    session: AsyncSession = Depends(get_session),
) -> EventSourceResponse:
    topic = await get_or_404(session, Topic, topic_id, "Topic not found")

    with turn_slot("topic", topic_id):
        user_msg, attachments = await persist_user_turn(session, "topic", topic_id, payload)
        # Snapshot history + system context now, before the session closes.
        system_prompt = await build_system_context(session, topic)
        if payload.workspace_context is not None:
            system_prompt += "\n\n" + await workspace_turn_context(
                session, payload.workspace_context
            )
        history = await snapshot_history(
            session, "topic", topic_id, prompt_override=payload.prompt_override
        )
        settings = await resolve_turn_settings(
            session, topic_id=topic_id, model_override=payload.model
        )
        return EventSourceResponse(
            stream_turn(
                "topic",
                topic_id,
                system_prompt=system_prompt,
                history=history,
                echo=user_echo("topic", user_msg, attachments),
                settings=settings,
            )
        )


@router.post(
    "/headless",
    response_model=HeadlessReply,
    dependencies=[Depends(get_topic_or_404), Depends(require_local)],
)
async def post_headless(
    topic_id: int, payload: HeadlessPost, session: AsyncSession = Depends(get_session)
) -> HeadlessReply:
    """Post a user message and wait for its reply (the MCP ``post_message`` tool).

    One turn at a time: 409 while another runs in the topic, or when the user
    stops this one. Bounded by the scheduled run timeout (504).
    """
    timeout = await resolve_scheduled_run_timeout_seconds(session)
    await session.close()  # not held for the whole turn
    with turn_refusals():
        try:
            result = await run_topic_turn_with_timeout(topic_id, payload.content, float(timeout))
        except TimeoutError:
            raise HTTPException(
                status.HTTP_504_GATEWAY_TIMEOUT, f"Assistant turn timed out after {timeout}s"
            ) from None
        except (turn_lifecycle.TurnBusy, turn_lifecycle.TurnStopped):
            raise
        except Exception as exc:  # the caller reads the detail, not a bare 500
            logger.exception("Headless turn in topic %s failed", topic_id)
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY, f"The assistant turn failed: {exc}"
            ) from exc
    return HeadlessReply(
        reply=result.reply,
        message_id=result.reply_message_id,
        awaiting_approval=result.awaiting_approval,
    )

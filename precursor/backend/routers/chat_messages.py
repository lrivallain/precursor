"""Chat message endpoints — list, delete, and stream turns for flat chat sessions.

Mirrors the topic chat router but targets ``Chat`` containers (no GitHub issue
context). Turn preparation and streaming are shared with it through
:mod:`precursor.backend.services.conversation_turn`.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status
from sqlalchemy.ext.asyncio import AsyncSession
from sse_starlette.sse import EventSourceResponse

from precursor.backend.db import get_session
from precursor.backend.lookups import get_or_404
from precursor.backend.models import (
    Chat,
    Message,
    NoteDraftAttachment,
)
from precursor.backend.routers.deps import get_chat_or_404, turn_slot
from precursor.backend.schemas import (
    ChatRequest,
    CompactRequest,
    ContextEstimateRead,
    MessageRead,
    MessageUpdate,
    NoteDraftAttachmentRead,
    NotesAppendRequest,
    NotesAppendResponse,
    NotesDraftResponse,
    NotesDraftSaveRequest,
    NotesRephraseRequest,
    NotesRephraseResponse,
    RewindRequest,
    RewindResult,
    SteerRead,
    SteerRequest,
    StoppedTurn,
    SuggestNameResponse,
    TurnIndexRead,
)
from precursor.backend.services import notes as notes_service
from precursor.backend.services import skills as skills_service
from precursor.backend.services.artifacts import workspace_turn_context
from precursor.backend.services.chat_autoname import schedule_autoname, suggest_chat_name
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
from precursor.backend.services.llm.one_shot import complete_once
from precursor.backend.services.turn_engine import (
    apply_chat_system_prompt,
    build_chat_system_context,
)
from precursor.backend.services.turn_lifecycle import cancel_running_turns
from precursor.backend.services.turn_steering import enqueue as enqueue_steer

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/chats/{chat_id}/messages", tags=["chat"])


@router.get("", response_model=list[MessageRead], dependencies=[Depends(get_chat_or_404)])
async def list_messages(
    chat_id: int,
    limit: int | None = None,
    before_id: int | None = None,
    session: AsyncSession = Depends(get_session),
) -> list[Message]:
    """List a chat's transcript, optionally as a cursor-paginated window.

    See the topic message router for the windowing semantics: no params returns
    the full transcript chronologically; ``limit`` returns the most recent
    ``limit`` rows; ``before_id`` pages further back. Slices come back oldest
    first.
    """
    return await list_container_messages(session, "chat", chat_id, limit=limit, before_id=before_id)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(get_chat_or_404)])
async def clear_messages(
    chat_id: int,
    session: AsyncSession = Depends(get_session),
) -> None:
    """Wipe the transcript for a chat. The chat row itself is kept."""
    # A reply still generating would otherwise land after the wipe.
    await cancel_running_turns("chat", chat_id)
    await clear_container_messages(session, "chat", chat_id)


@router.delete("/{message_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_message(
    chat_id: int,
    message_id: int,
    session: AsyncSession = Depends(get_session),
) -> None:
    """Hard-delete a single message."""
    await delete_container_message(session, "chat", chat_id, message_id)


@router.patch("/{message_id}", response_model=MessageRead)
async def edit_message(
    chat_id: int,
    message_id: int,
    payload: MessageUpdate,
    session: AsyncSession = Depends(get_session),
) -> Message:
    """Edit an assistant reply in place; the model's original is kept to restore."""
    return await edit_container_message(session, "chat", chat_id, message_id, payload.content)


@router.get("/turns", response_model=list[TurnIndexRead], dependencies=[Depends(get_chat_or_404)])
async def list_turns(
    chat_id: int,
    session: AsyncSession = Depends(get_session),
) -> list[TurnIndexEntry]:
    """The chat's turn index (one entry per prompt) for the transcript timeline."""
    return await list_container_turns(session, "chat", chat_id)


@router.post("/rewind", response_model=RewindResult, dependencies=[Depends(get_chat_or_404)])
async def rewind_messages(
    chat_id: int,
    payload: RewindRequest,
    session: AsyncSession = Depends(get_session),
) -> RewindResult:
    """Rewind the chat: delete the turn opened by ``from_message_id`` and everything after."""
    deleted = await rewind_container(
        session, "chat", chat_id, payload.from_message_id, payload.through_message_id
    )
    return RewindResult(deleted=deleted)


@router.post(
    "/compact",
    response_model=MessageRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(get_chat_or_404)],
)
async def compact_messages(
    chat_id: int,
    payload: CompactRequest,
    session: AsyncSession = Depends(get_session),
) -> Message:
    """Summarise the chat so far into a compaction marker (see services/compaction)."""
    try:
        return await compact_container(session, "chat", chat_id, instructions=payload.instructions)
    except CompactionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc


@router.get("/context", response_model=ContextEstimateRead, dependencies=[Depends(get_chat_or_404)])
async def context_estimate(
    chat_id: int,
    session: AsyncSession = Depends(get_session),
) -> ContextEstimate:
    """Estimated tokens of history the next turn sends to the model."""
    return await estimate_context(session, "chat", chat_id)


@router.post(
    "/stop", status_code=status.HTTP_204_NO_CONTENT, dependencies=[Depends(get_chat_or_404)]
)
async def stop_turn(chat_id: int) -> None:
    """Stop the turn generating in this chat.

    A turn runs on when its stream's client goes away (a reload must not lose
    it), so stopping one is this explicit request rather than a disconnect.
    """
    await cancel_running_turns("chat", chat_id)


@router.post("/steer", response_model=SteerRead, dependencies=[Depends(get_chat_or_404)])
async def steer_turn(chat_id: int, payload: SteerRequest) -> SteerRead:
    """Hand a message to the turn running in this chat, at its next model round."""
    item = enqueue_steer("chat", chat_id, payload.turn_id, payload.content)
    return SteerRead(queued=item is not None, steer_id=item.id if item else None)


@router.post("/stopped", response_model=list[MessageRead])
async def save_stopped_turn(
    chat_id: int,
    payload: StoppedTurn,
    session: AsyncSession = Depends(get_session),
) -> list[Message]:
    """Persist the partial reply and the in-flight tool calls when the user stops."""
    if await session.get(Chat, chat_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Chat not found")
    # The turn itself must be gone before its partial reply is saved.
    await cancel_running_turns("chat", chat_id)
    return await save_stopped_container_turn(
        session, "chat", chat_id, payload.content, payload.tool_call_ids, payload.reasoning
    )


@router.post("/stream")
async def stream_chat(
    chat_id: int,
    payload: ChatRequest,
    session: AsyncSession = Depends(get_session),
) -> EventSourceResponse:
    chat = await get_or_404(session, Chat, chat_id, "Chat not found")

    with turn_slot("chat", chat_id):
        user_msg, attachments = await persist_user_turn(session, "chat", chat_id, payload)

        # A chat created with a placeholder title gets a real one derived from this
        # prompt. Fired as a detached task rather than awaited: naming is a side
        # errand, and the answer must not wait on it. It typically lands while the
        # reply is still streaming. Retries are included — the flag stays set until a
        # name actually sticks, and a retried turn is often the one that succeeds.
        # `prompt_override` is preferred so a skill invocation names the chat after
        # what it actually asked rather than after `/to-en …`.
        if chat.autoname_pending:
            schedule_autoname(chat_id, prompt=payload.prompt_override or user_msg.content)

        # Snapshot history + system context now, before the session closes.
        system_prompt = await build_chat_system_context(session, chat)
        if payload.workspace_context is not None:
            system_prompt += "\n\n" + await workspace_turn_context(
                session, payload.workspace_context
            )
        history = await snapshot_history(
            session, "chat", chat_id, prompt_override=payload.prompt_override
        )

        # When the chat opts into system-prompt mode, reassert the description as a
        # mandatory instruction on every user turn (no-op otherwise). The description
        # may reference skills (``/rewrite``), expanded here while the session is open.
        history = apply_chat_system_prompt(
            chat,
            history,
            description=await skills_service.expand_references(session, chat.description or ""),
        )

        settings = await resolve_turn_settings(
            session, chat_id=chat_id, model_override=payload.model
        )
        return EventSourceResponse(
            stream_turn(
                "chat",
                chat_id,
                system_prompt=system_prompt,
                history=history,
                echo=user_echo("chat", user_msg, attachments),
                settings=settings,
            )
        )


@router.post("/suggest-name", response_model=SuggestNameResponse)
async def suggest_name(
    chat_id: int,
    session: AsyncSession = Depends(get_session),
) -> SuggestNameResponse:
    """Rename this chat from its transcript (the ``/suggest-name`` command)."""
    chat = await get_or_404(session, Chat, chat_id, "Chat not found")
    return SuggestNameResponse(title=await suggest_chat_name(session, chat))


@router.post("/notes/rephrase", response_model=NotesRephraseResponse)
async def notes_rephrase(
    chat_id: int,
    payload: NotesRephraseRequest,
    session: AsyncSession = Depends(get_session),
) -> NotesRephraseResponse:
    """Clean up rough notes via the LLM (no persistence)."""
    chat = await get_or_404(session, Chat, chat_id, "Chat not found")
    user_prompt = notes_service.build_rephrase_user_prompt(
        container_label="Chat",
        title=chat.title,
        instruction=(payload.instruction or "").strip(),
        text=payload.text,
    )
    result = await complete_once(
        session,
        system=notes_service.REPHRASE_SYSTEM,
        user=user_prompt,
        usage_source="/notes rephrase",
        chat_id=chat_id,
    )
    return NotesRephraseResponse(text=result.text or payload.text)


@router.post("/notes/append", response_model=NotesAppendResponse)
async def notes_append(
    chat_id: int,
    payload: NotesAppendRequest,
    session: AsyncSession = Depends(get_session),
) -> NotesAppendResponse:
    """Persist freeform notes verbatim as a user message in the chat."""
    if await session.get(Chat, chat_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Chat not found")
    return await notes_service.append_notes(
        kind="chat",
        container_id=chat_id,
        text=payload.text,
        attachment_ids=payload.attachment_ids,
    )


@router.get(
    "/notes/draft",
    response_model=NotesDraftResponse,
    dependencies=[Depends(get_chat_or_404)],
)
async def notes_draft_get(
    chat_id: int,
    session: AsyncSession = Depends(get_session),
) -> NotesDraftResponse:
    return await notes_service.get_notes_draft(session, kind="chat", container_id=chat_id)


@router.put("/notes/draft", response_model=NotesDraftResponse)
async def notes_draft_save(
    chat_id: int,
    payload: NotesDraftSaveRequest,
    session: AsyncSession = Depends(get_session),
) -> NotesDraftResponse:
    if await session.get(Chat, chat_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Chat not found")
    return await notes_service.save_notes_draft(
        session, kind="chat", container_id=chat_id, text=payload.text
    )


@router.delete(
    "/notes/draft",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(get_chat_or_404)],
)
async def notes_draft_delete(
    chat_id: int,
    session: AsyncSession = Depends(get_session),
) -> None:
    await notes_service.delete_notes_draft(session, kind="chat", container_id=chat_id)


@router.get(
    "/notes/attachments",
    response_model=list[NoteDraftAttachmentRead],
    dependencies=[Depends(get_chat_or_404)],
)
async def notes_attachments_list(
    chat_id: int,
    session: AsyncSession = Depends(get_session),
) -> list[NoteDraftAttachment]:
    return await notes_service.list_notes_attachments(session, kind="chat", container_id=chat_id)


@router.post(
    "/notes/attachments",
    response_model=NoteDraftAttachmentRead,
    status_code=status.HTTP_201_CREATED,
)
async def notes_attachments_upload(
    chat_id: int,
    file: UploadFile = File(...),
    session: AsyncSession = Depends(get_session),
) -> NoteDraftAttachment:
    if await session.get(Chat, chat_id) is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Chat not found")
    return await notes_service.upload_notes_attachment(
        session, kind="chat", container_id=chat_id, file=file
    )


@router.delete(
    "/notes/attachments/{attachment_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(get_chat_or_404)],
)
async def notes_attachments_delete(
    chat_id: int,
    attachment_id: int,
    session: AsyncSession = Depends(get_session),
) -> None:
    await notes_service.delete_notes_attachment(
        session, kind="chat", container_id=chat_id, attachment_id=attachment_id
    )

"""Chat CRUD endpoints."""

from __future__ import annotations

from datetime import timedelta
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.clock import utcnow
from precursor.backend.db import get_session
from precursor.backend.models import Chat, Message, MessageRole, Topic
from precursor.backend.schemas import (
    ChatCreate,
    ChatRead,
    ChatUpdate,
    MessageRead,
    TopicNoteDraft,
    TopicNoteDraftRequest,
    TopicNoteSend,
)
from precursor.backend.schemas.sub_session import ChatStart, SubSessionSent
from precursor.backend.schemas.topic import TopicRead
from precursor.backend.services import chat_delete, side_chat_notes, step_plans
from precursor.backend.services import roles as roles_service
from precursor.backend.services.collections import (
    resolve_collection_default_role,
    resolve_collection_id,
)
from precursor.backend.services.conversation_llm import validate_selection
from precursor.backend.services.events import (
    publish_read_changed,
    publish_step_plan_changed,
    publish_topic_changed,
)
from precursor.backend.services.side_chats import (
    discard_if_untouched,
    to_chat_read,
    to_chat_reads,
)
from precursor.backend.services.slugs import allocate_unique_slug, slugify
from precursor.backend.services.sub_sessions import spawn as spawn_service
from precursor.backend.services.sub_sessions import status as status_service
from precursor.backend.services.sub_sessions.common import SubSessionError
from precursor.backend.services.unread import message_unread_counts

router = APIRouter(prefix="/api/chats", tags=["chats"])


@router.get("", response_model=list[ChatRead])
async def list_chats(
    q: str | None = None,
    session: AsyncSession = Depends(get_session),
) -> list[ChatRead]:
    """List non-archived chats in a fixed creation order (newest first).

    Ordering by creation (not ``updated_at``) keeps the list stable: opening or
    replying to a chat never reshuffles it, so it stays easy to follow.
    """
    stmt = (
        select(Chat)
        .where(Chat.archived_at.is_(None), Chat.step_id.is_(None), Chat.step_plan_id.is_(None))
        .order_by(Chat.created_at.desc(), Chat.id.desc())
    )
    if q:
        like = f"%{q.lower()}%"
        stmt = stmt.where(Chat.title.ilike(like))
    result = await session.execute(stmt)
    chats = list(result.scalars().all())

    # Compute unread counts.
    chat_ids = [c.id for c in chats]
    unread_by_id: dict[int, int] = {}
    if chat_ids:
        unread_by_id = await message_unread_counts(
            session, Chat, Message.chat_id, container_ids=chat_ids
        )

    return await to_chat_reads(session, chats, unread_by_id)


@router.get("/archived", response_model=list[ChatRead])
async def list_archived_chats(
    session: AsyncSession = Depends(get_session),
) -> list[ChatRead]:
    """Flat list of archived chats, most recently archived first."""
    result = await session.execute(
        select(Chat)
        .where(Chat.archived_at.is_not(None), Chat.step_id.is_(None), Chat.step_plan_id.is_(None))
        .order_by(Chat.archived_at.desc())
    )
    return await to_chat_reads(session, list(result.scalars().all()))


@router.post("", response_model=ChatRead, status_code=status.HTTP_201_CREATED)
async def create_chat(
    payload: ChatCreate,
    session: AsyncSession = Depends(get_session),
) -> ChatRead:
    """Create a new chat.

    Unlike topics, a chat's default slug is a random UUID rather than one derived
    from the title — so the common "New chat" default doesn't produce a wall of
    ``new-chat``, ``new-chat-2``… URLs. An explicit slug (or one set later in
    settings) still wins.
    """
    base = slugify(payload.slug) if payload.slug else uuid4().hex
    await validate_selection(session, payload.llm_selection)
    slug = await allocate_unique_slug(session, base or uuid4().hex, Chat)
    chat = Chat(
        title=payload.title,
        slug=slug,
        description=payload.description,
        description_as_system_prompt=payload.description_as_system_prompt,
        pinned=payload.pinned,
        role=await roles_service.require_role(session, payload.role),
        approval_policy=payload.approval_policy,
        llm_selection=payload.llm_selection.model_dump_json() if payload.llm_selection else None,
        autoname_pending=payload.autoname,
    )
    session.add(chat)
    await session.commit()
    return await to_chat_read(session, chat)


@router.post("/start", response_model=SubSessionSent, status_code=status.HTTP_201_CREATED)
async def start_chat(
    payload: ChatStart, session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    """Start a chat on ``prompt`` and run its first turn in the background.

    What the quick prompt bar sends. Open to a paired device and a satellite's
    local UI (ADR-0003), unlike ``POST /api/sessions`` (local only): it does no
    more than the chat UI they already have.
    """
    try:
        conv, _row = await spawn_service.spawn(
            session,
            kind="chat",
            prompt=payload.prompt,
            title=None,
            parent_public_id=None,
            model=None,
            role=None,
            notify_parent=False,
        )
    except SubSessionError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return {**await status_service.describe(session, conv), "cursor": 0}


@router.get("/by-slug/{slug}", response_model=ChatRead)
async def get_chat_by_slug(slug: str, session: AsyncSession = Depends(get_session)) -> ChatRead:
    """Resolve a chat by its slug (for /chats/<slug> deep links)."""
    result = await session.execute(select(Chat).where(Chat.slug == slug))
    chat = result.scalar_one_or_none()
    if chat is None:
        raise HTTPException(status_code=404, detail="Chat not found")
    return await to_chat_read(session, chat)


@router.get("/by-public-id/{public_id}", response_model=ChatRead)
async def get_chat_by_public_id(
    public_id: str, session: AsyncSession = Depends(get_session)
) -> ChatRead:
    chat = await session.scalar(select(Chat).where(Chat.public_id == public_id))
    if chat is None:
        raise HTTPException(status_code=404, detail="Chat not found")
    return await to_chat_read(session, chat)


@router.get("/{chat_id}", response_model=ChatRead)
async def get_chat(
    chat_id: int,
    session: AsyncSession = Depends(get_session),
) -> ChatRead:
    """Get a specific chat."""
    chat = await session.get(Chat, chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found")
    return await to_chat_read(session, chat)


@router.patch("/{chat_id}", response_model=ChatRead)
async def update_chat(
    chat_id: int,
    payload: ChatUpdate,
    session: AsyncSession = Depends(get_session),
) -> ChatRead:
    """Update a chat."""
    chat = await session.get(Chat, chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found")

    if payload.title is not None:
        chat.title = payload.title
        # A title the user chose settles the name — a queued auto-name must not
        # come along afterwards and overwrite it.
        chat.autoname_pending = False
    if payload.description is not None:
        chat.description = payload.description
    if payload.description_as_system_prompt is not None:
        chat.description_as_system_prompt = payload.description_as_system_prompt
    if payload.pinned is not None:
        chat.pinned = payload.pinned
    if "role" in payload.model_fields_set:
        chat.role = await roles_service.require_role(session, payload.role)
    if "approval_policy" in payload.model_fields_set:
        chat.approval_policy = payload.approval_policy
    if "llm_selection" in payload.model_fields_set:
        await validate_selection(session, payload.llm_selection)
        chat.llm_selection = (
            payload.llm_selection.model_dump_json() if payload.llm_selection else None
        )
    if payload.slug is not None:
        slug = await allocate_unique_slug(session, payload.slug, Chat, exclude_id=chat.id)
        chat.slug = slug

    await session.commit()
    return await to_chat_read(session, chat)


@router.delete("/{chat_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_chat(
    chat_id: int,
    session: AsyncSession = Depends(get_session),
) -> None:
    """Permanently delete a chat and its messages."""
    chat = await session.get(Chat, chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found")
    await chat_delete.delete_chat(session, chat)


@router.post("/{chat_id}/discard", status_code=status.HTTP_204_NO_CONTENT)
async def discard_untouched_side_chat(
    chat_id: int,
    session: AsyncSession = Depends(get_session),
) -> None:
    """Delete a side chat the user left without using it (``409`` keeps it)."""
    parent_topic_id = await discard_if_untouched(session, chat_id)
    if parent_topic_id is not None:
        await publish_topic_changed(parent_topic_id)


@router.post("/{chat_id}/topic-note/draft", response_model=TopicNoteDraft)
async def draft_topic_note(
    chat_id: int,
    payload: TopicNoteDraftRequest,
    session: AsyncSession = Depends(get_session),
) -> TopicNoteDraft:
    """Have the model sum up a side chat for its parent topic (nothing saved)."""
    text, topic = await side_chat_notes.draft_topic_note(
        session, chat_id, instructions=payload.instructions
    )
    return TopicNoteDraft(text=text, topic_id=topic.id, topic_title=topic.title)


@router.post(
    "/{chat_id}/topic-note", response_model=MessageRead, status_code=status.HTTP_201_CREATED
)
async def send_topic_note(
    chat_id: int,
    payload: TopicNoteSend,
    session: AsyncSession = Depends(get_session),
) -> MessageRead:
    """File a (reviewed) note into the side chat's parent topic."""
    return await side_chat_notes.send_topic_note(session, chat_id, payload.text)


@router.post("/{chat_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def mark_chat_read(
    chat_id: int,
    session: AsyncSession = Depends(get_session),
) -> None:
    """Mark a chat as fully read."""
    chat = await session.get(Chat, chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found")
    chat.last_read_at = utcnow()
    await session.commit()
    # Let other tabs clear this chat's badge/counter in real time.
    await publish_read_changed(chat_id=chat_id)


@router.post("/{chat_id}/unread", status_code=status.HTTP_204_NO_CONTENT)
async def mark_chat_unread(
    chat_id: int,
    session: AsyncSession = Depends(get_session),
) -> None:
    chat = await session.get(Chat, chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found")
    latest = await session.scalar(
        select(Message.created_at)
        .where(Message.chat_id == chat_id)
        .where(Message.role != MessageRole.USER)
        .order_by(Message.created_at.desc())
        .limit(1)
    )
    chat.last_read_at = (latest or utcnow()) - timedelta(microseconds=1)
    await session.commit()
    await publish_read_changed(chat_id=chat_id)


@router.post("/{chat_id}/archive", response_model=ChatRead)
async def archive_chat(
    chat_id: int,
    session: AsyncSession = Depends(get_session),
) -> ChatRead:
    """Archive a chat."""
    chat = await session.get(Chat, chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found")
    chat.archived_at = utcnow()
    await session.commit()
    if chat.parent_topic_id is not None:
        await publish_topic_changed(chat.parent_topic_id)
    return await to_chat_read(session, chat)


@router.post("/{chat_id}/unarchive", response_model=ChatRead)
async def unarchive_chat(
    chat_id: int,
    session: AsyncSession = Depends(get_session),
) -> ChatRead:
    """Restore an archived chat."""
    chat = await session.get(Chat, chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found")
    chat.archived_at = None
    await session.commit()
    if chat.parent_topic_id is not None:
        await publish_topic_changed(chat.parent_topic_id)
    return await to_chat_read(session, chat)


@router.post("/{chat_id}/promote", response_model=TopicRead)
async def promote_chat_to_topic(
    chat_id: int,
    collection_id: int | None = None,
    parent_id: int | None = None,
    session: AsyncSession = Depends(get_session),
) -> Topic:
    """Promote a flat chat into a full topic.

    Creates a topic from the chat's title/description, re-parents every message
    onto the new topic (clearing chat_id), then deletes the now-empty chat. The
    transcript is preserved verbatim.

    Chats have no collection of their own, so the caller passes the one it is
    looking at; anything unresolvable falls back to the default. Leaving it null
    would strand the topic — no collection filter matches a null membership.

    A side chat becomes a sub-topic of the topic it was started from, in that
    topic's collection: a subtree never spans collections, so ``collection_id``
    is ignored then.

    For any other chat the caller may pick ``parent_id`` (a topic to nest under;
    omitted means top level). The topic then lands in the parent's collection, so
    ``collection_id`` only applies to top-level promotions.
    """
    chat = await session.get(Chat, chat_id)
    if not chat:
        raise HTTPException(status_code=404, detail="Chat not found")

    parent_ref = chat.parent_topic_id if chat.parent_topic_id is not None else parent_id
    parent = await session.get(Topic, parent_ref) if parent_ref is not None else None
    if parent_ref is not None and parent is None and chat.parent_topic_id is None:
        raise HTTPException(status_code=404, detail="Parent topic not found")
    resolved_collection_id = (
        parent.collection_id
        if parent is not None and parent.collection_id is not None
        else await resolve_collection_id(session, collection_id)
    )
    topic = Topic(
        title=chat.title,
        llm_selection=chat.llm_selection,
        slug=await allocate_unique_slug(session, slugify(chat.title) or "topic", Topic),
        description=chat.description,
        pinned=chat.pinned,
        parent_id=parent.id if parent is not None else None,
        collection_id=resolved_collection_id,
        # Keep the quoted reply: the transcript alone lacks what it answered.
        seed_content=chat.seed_content,
        role=await resolve_collection_default_role(session, resolved_collection_id),
        approval_policy=chat.approval_policy,
    )
    session.add(topic)
    await session.flush()  # assign topic.id

    # Move the transcript over: exactly-one-container constraint stays satisfied
    # because we set topic_id and clear chat_id in the same statement.
    await session.execute(
        update(Message).where(Message.chat_id == chat_id).values(topic_id=topic.id, chat_id=None)
    )
    moved_plans = await step_plans.transfer_chat_source(session, chat_id, topic.id)
    parent_topic_id = chat.parent_topic_id
    await session.delete(chat)
    await session.commit()
    await session.refresh(topic)
    await publish_topic_changed(topic.id)
    for plan_id in moved_plans:
        await publish_step_plan_changed(plan_id)
    if parent_topic_id is not None:
        await publish_topic_changed(parent_topic_id)
    return topic

"""Chats a plugin creates and keeps a list of (a voice assistant's sessions, say).

Unlike ``ensure_chat`` (one chat per owner), these are as many as the plugin
starts. The list is kept in one setting row per owner, by public id (SQLite
reuses a deleted row's integer id); a chat deleted or archived in the app
drops out of it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from uuid import uuid4

from sqlalchemy import exists, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.clock import utcnow
from precursor.backend.models import Chat, Message, NoteDraft, Reminder
from precursor.backend.services import chat_delete, turn_lifecycle
from precursor.backend.services.app_settings import _get_db_value
from precursor.backend.services.events import publish_chat_changed
from precursor.backend.services.loop_lock import LoopLock
from precursor.backend.services.plugin_conversations import (
    PLUGIN_CHAT_WRITES,
    ConversationRef,
    PluginConversationError,
    conversation_ref,
    ensured_chat_key,
)
from precursor.backend.services.setting_rows import store_setting
from precursor.backend.services.slugs import allocate_unique_slug

#: The newest chats are kept; older ones stay in the app, off the plugin's list.
_KEEP = 500
_LOCK = LoopLock()


@dataclass(frozen=True)
class OwnedChat:
    chat: ConversationRef
    created_at: datetime
    #: When it was last used: its newest message, else its creation.
    updated_at: datetime


def _key(owner: str) -> str:
    return f"plugin_chats:{owner}"


async def _ids(session: AsyncSession, owner: str) -> list[str]:
    value = await _get_db_value(session, _key(owner))
    return [v for v in value if isinstance(v, str)] if isinstance(value, list) else []


async def create_chat(
    session: AsyncSession, owner: str, *, title: str, system_prompt: str | None = None
) -> ConversationRef:
    """A new chat on ``owner``'s list (newest first). Commits ``session``."""
    async with _LOCK:
        chat = Chat(
            title=title.strip()[:200] or "Chat",
            slug=await allocate_unique_slug(session, uuid4().hex, Chat),
        )
        if system_prompt is not None:
            chat.description = system_prompt
            chat.description_as_system_prompt = True
        session.add(chat)
        await session.flush()
        ids = [chat.public_id, *await _ids(session, owner)][:_KEEP]
        await store_setting(session, _key(owner), ids)
        await session.commit()
    await publish_chat_changed(chat.id)
    return conversation_ref("chat", chat)


async def owned_chats(session: AsyncSession, owner: str, limit: int = 50) -> list[OwnedChat]:
    """``owner``'s chats still in the app (not deleted or archived), last used first."""
    ids = await _ids(session, owner)
    if not ids:
        return []
    last_message = (
        select(Message.chat_id, func.max(Message.created_at).label("at"))
        .join(Chat, Chat.id == Message.chat_id)
        .where(Chat.public_id.in_(ids))
        .group_by(Message.chat_id)
        .subquery()
    )
    used = func.coalesce(last_message.c.at, Chat.created_at)
    rows = (
        await session.execute(
            select(Chat, used)
            .outerjoin(last_message, last_message.c.chat_id == Chat.id)
            .where(Chat.public_id.in_(ids), Chat.archived_at.is_(None))
            .order_by(used.desc(), Chat.id.desc())
            .limit(max(1, limit))
        )
    ).all()
    return [OwnedChat(conversation_ref("chat", c), c.created_at, at) for c, at in rows]


async def _owned(session: AsyncSession, owner: str, public_id: str) -> Chat:
    if public_id not in await _ids(session, owner):
        raise PluginConversationError("not one of this plugin's chats")
    chat = await session.scalar(select(Chat).where(Chat.public_id == public_id))
    if chat is None:
        raise PluginConversationError("chat not found")
    return chat


async def owned_chat(session: AsyncSession, owner: str, chat_id: int) -> Chat:
    """Chat ``chat_id`` if ``owner`` keeps it (``create_chat`` or ``ensure_chat``),
    else :class:`PluginConversationError`."""
    chat = await session.get(Chat, chat_id)
    if chat is None:
        raise PluginConversationError("chat not found")
    ensured = await _get_db_value(session, ensured_chat_key(owner))
    if chat.public_id != ensured and chat.public_id not in await _ids(session, owner):
        raise PluginConversationError("not one of this plugin's chats")
    return chat


async def rename_chat(session: AsyncSession, owner: str, public_id: str, title: str) -> None:
    """Retitle one of ``owner``'s chats (the app's auto-naming leaves it alone after)."""
    chat = await _owned(session, owner, public_id)
    chat.title = title.strip()[:200] or chat.title
    chat.autoname_pending = False
    await session.commit()
    await publish_chat_changed(chat.id)


async def archive_chat(session: AsyncSession, owner: str, public_id: str) -> None:
    """Archive one of ``owner``'s chats: off the plugin's list, still in the app's archive."""
    chat = await _owned(session, owner, public_id)
    chat.archived_at = utcnow()
    await session.commit()
    await publish_chat_changed(chat.id)


async def discard_chat(session: AsyncSession, owner: str, public_id: str) -> bool:
    """Delete one of ``owner``'s chats if it was never used; True when deleted.

    For a session opened and left without a word, which would otherwise pile
    up in the plugin's list and the app's archive. Used means a message, or
    something done to it in the app (archived, pinned, a reminder, a notes
    draft). A chat with a turn running or starting is kept too: the chat is
    held while it is checked and deleted, so a turn can't start meanwhile.
    Its canvases go with it, as when the user deletes a chat. A chat already
    deleted in the app just leaves the plugin's list (False).
    """
    async with _LOCK:
        ids = await _ids(session, owner)
        if public_id not in ids:
            raise PluginConversationError("not one of this plugin's chats")
        chat = await session.scalar(select(Chat).where(Chat.public_id == public_id))
        if chat is None:
            await store_setting(session, _key(owner), [i for i in ids if i != public_id])
            await session.commit()
            return False
        try:
            # The reservation keeps a turn from starting; the write lock keeps
            # the plugin's own lines (append_chat_message) out meanwhile.
            with turn_lifecycle.reserved("chat", chat.id):
                async with PLUGIN_CHAT_WRITES:
                    if await _used(session, chat):
                        return False
                    chat_id = chat.id
                    await store_setting(session, _key(owner), [i for i in ids if i != public_id])
                    await chat_delete.delete_chat(session, chat)
        except turn_lifecycle.TurnBusy:
            return False
    await publish_chat_changed(chat_id)
    return True


async def _used(session: AsyncSession, chat: Chat) -> bool:
    if chat.pinned or chat.archived_at is not None:
        return True
    return any(
        [
            await session.scalar(select(exists().where(model.chat_id == chat.id)))
            for model in (Message, Reminder, NoteDraft)
        ]
    )

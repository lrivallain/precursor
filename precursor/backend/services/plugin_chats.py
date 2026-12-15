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

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.clock import utcnow
from precursor.backend.models import Chat
from precursor.backend.services.app_settings import _get_db_value
from precursor.backend.services.events import publish_chat_changed
from precursor.backend.services.loop_lock import LoopLock
from precursor.backend.services.plugin_conversations import (
    ConversationRef,
    PluginConversationError,
    _ref,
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
        chat = Chat(title=title, slug=await allocate_unique_slug(session, uuid4().hex, Chat))
        if system_prompt is not None:
            chat.description = system_prompt
            chat.description_as_system_prompt = True
        session.add(chat)
        await session.flush()
        ids = [chat.public_id, *await _ids(session, owner)][:_KEEP]
        await store_setting(session, _key(owner), ids)
        await session.commit()
    await publish_chat_changed(chat.id)
    return _ref("chat", chat)


async def owned_chats(session: AsyncSession, owner: str, limit: int = 50) -> list[OwnedChat]:
    """``owner``'s chats still in the app (not deleted or archived), most recent first."""
    ids = await _ids(session, owner)
    if not ids:
        return []
    rows = (
        await session.scalars(
            select(Chat)
            .where(Chat.public_id.in_(ids), Chat.archived_at.is_(None))
            .order_by(Chat.updated_at.desc())
            .limit(max(1, limit))
        )
    ).all()
    return [OwnedChat(_ref("chat", c), c.created_at, c.updated_at) for c in rows]


async def _owned(session: AsyncSession, owner: str, public_id: str) -> Chat:
    if public_id not in await _ids(session, owner):
        raise PluginConversationError("not one of this plugin's chats")
    chat = await session.scalar(select(Chat).where(Chat.public_id == public_id))
    if chat is None:
        raise PluginConversationError("chat not found")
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

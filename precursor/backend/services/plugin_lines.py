"""Lines a plugin stores in a topic or chat, under a kind of its own, and reads back.

A plugin that ran an exchange itself (a voice assistant heard the user and
answered) keeps it in the conversation: each finished line a message, its
``kind`` naming who said it (``"jarvis.voice"``), so the view can show the
speaker with the label and icon the plugin registered. The model still reads
each line by its role.
"""

from __future__ import annotations

import re

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.models import Message, MessageRole
from precursor.backend.models.message import PLUGIN_KIND_SEPARATOR
from precursor.backend.services.events import publish_message_changed, publish_message_changed_chat
from precursor.backend.services.loop_lock import LoopLock
from precursor.backend.services.plugin_targets import (
    ChatLine,
    Conversation,
    PluginConversationError,
    SpokenRole,
    TurnKind,
    load_target,
    target_of,
)

# ``Message.kind`` is a String(32). The dot keeps a plugin's kinds apart from
# core's (``compaction``, ``wakeup``, ...), which never contain one.
MESSAGE_KIND_MAX = 32
_NAME = r"[a-z0-9][a-z0-9_-]*"
_MESSAGE_KIND = re.compile(rf"{_NAME}(?:\.{_NAME})+")
_KIND_PREFIX = re.compile(rf"(?:{_NAME}\.)+")
_KIND_RULES = f"lowercase letters, digits, '-' and '_', at most {MESSAGE_KIND_MAX} characters"

#: Held by a plugin's line from its "conversation exists" check to its commit,
#: and by ``plugin_chats.discard_chat`` from its "never used" check to the
#: delete, so a line can't land in a chat being discarded.
PLUGIN_CHAT_WRITES = LoopLock()


def check_message_kind(kind: str) -> str:
    """``kind`` if a plugin may store it, else :class:`PluginConversationError`."""
    if len(kind) > MESSAGE_KIND_MAX or not _MESSAGE_KIND.fullmatch(kind):
        raise PluginConversationError(
            f"message kind {kind!r} must be namespaced like 'myplugin{PLUGIN_KIND_SEPARATOR}voice'"
            f" ({_KIND_RULES})"
        )
    return kind


def check_kind_prefix(prefix: str) -> str:
    """``prefix`` if it names a plugin's kinds (``"jarvis."``), else
    :class:`PluginConversationError`. The final dot keeps ``"jarvis"`` from
    also matching another plugin's ``"jarvis2.voice"``."""
    if len(prefix) > MESSAGE_KIND_MAX or not _KIND_PREFIX.fullmatch(prefix):
        raise PluginConversationError(
            f"kind prefix {prefix!r} must be a namespace ending with"
            f" '{PLUGIN_KIND_SEPARATOR}', like 'myplugin{PLUGIN_KIND_SEPARATOR}' ({_KIND_RULES})"
        )
    return prefix


async def _published(kind: TurnKind, container_id: int) -> None:
    if kind == "topic":
        await publish_message_changed(container_id)
    else:
        await publish_message_changed_chat(container_id)


async def append_message(
    session: AsyncSession,
    conversation: Conversation,
    role: SpokenRole,
    content: str,
    *,
    kind: str | None = None,
) -> None:
    """Store one finished line of an exchange the plugin ran itself, in a topic or chat.

    ``kind`` marks who said it (``"jarvis.voice"``), so the view can name the
    speaker with the label and icon the plugin's frontend registered for it.
    The model still reads the line by its role. A blank line is skipped.
    """
    if kind is not None:
        check_message_kind(kind)
    text = content.strip()
    if not text:
        return
    target, container_id = target_of(conversation)
    async with PLUGIN_CHAT_WRITES:
        await load_target(session, conversation)
        column = "topic_id" if target == "topic" else "chat_id"
        session.add(
            Message(role=MessageRole(role), content=text, kind=kind, **{column: container_id})
        )
        await session.commit()
    await _published(target, container_id)


async def append_chat_message(
    session: AsyncSession,
    chat_id: int,
    role: SpokenRole,
    content: str,
    *,
    kind: str | None = None,
) -> None:
    """``append_message`` for a chat named by its id."""
    await append_message(session, chat_id, role, content, kind=kind)


async def recent_messages(
    session: AsyncSession, conversation: Conversation, limit: int = 20
) -> list[ChatLine]:
    """The topic's or chat's last user and assistant lines, oldest first, with their kind."""
    target, container_id = target_of(conversation)
    if not isinstance(conversation, int):
        await load_target(session, conversation)
    return await recent_lines(session, target, container_id, limit)


async def recent_chat_messages(
    session: AsyncSession, chat_id: int, limit: int = 20
) -> list[ChatLine]:
    """``recent_messages`` for a chat named by its id."""
    return await recent_lines(session, "chat", chat_id, limit)


async def recent_lines(
    session: AsyncSession, target: TurnKind, container_id: int, limit: int
) -> list[ChatLine]:
    column = Message.topic_id if target == "topic" else Message.chat_id
    found = await session.execute(
        select(Message.role, Message.content, Message.kind)
        .where(
            column == container_id,
            Message.role.in_((MessageRole.USER, MessageRole.ASSISTANT)),
        )
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(max(1, limit))
    )
    lines = [
        ChatLine(
            role="user" if role == MessageRole.USER else "assistant", content=content, kind=kind
        )
        for role, content, kind in found.all()
        if content
    ]
    return lines[::-1]

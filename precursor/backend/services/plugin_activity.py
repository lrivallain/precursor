"""The topics and chats a plugin took part in, found by its message kinds.

A plugin that speaks in the user's conversations (a voice assistant started
from a topic) lists them in its own section without keeping a list: the
conversations holding a line under one of its kinds (``"jarvis.voice"``,
``"jarvis.delegated"``, ...) are the ones it took part in.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.models import Chat, Message, Topic
from precursor.backend.services.plugin_lines import check_kind_prefix
from precursor.backend.services.plugin_targets import ConversationRef, TurnKind, conversation_ref


@dataclass(frozen=True)
class PluginConversation:
    """A topic or chat holding the plugin's lines (its title is ``conversation.title``)."""

    conversation: ConversationRef
    #: Its newest message, any author's (aware UTC).
    last_activity: datetime


async def plugin_conversations(
    session: AsyncSession, kind_prefix: str, limit: int = 50
) -> list[PluginConversation]:
    """The topics and chats holding a message whose kind starts with
    ``kind_prefix`` (``"jarvis."``), latest activity first. Archived ones are
    left out, as in the sidebar."""
    prefix = check_kind_prefix(kind_prefix)
    limit = max(1, limit)
    found = [
        *await _took_part(session, "topic", prefix, limit),
        *await _took_part(session, "chat", prefix, limit),
    ]
    found.sort(key=lambda c: (c.last_activity, c.conversation.id), reverse=True)
    return found[:limit]


async def _took_part(
    session: AsyncSession, kind: TurnKind, prefix: str, limit: int
) -> list[PluginConversation]:
    model: type[Topic] | type[Chat] = Topic if kind == "topic" else Chat
    column = Message.topic_id if kind == "topic" else Message.chat_id
    marked = select(column).where(Message.kind.startswith(prefix, autoescape=True))
    last = (
        select(column.label("container_id"), func.max(Message.created_at).label("at"))
        .where(column.in_(marked))
        .group_by(column)
        .subquery()
    )
    rows = await session.execute(
        select(model, last.c.at)
        .join(last, last.c.container_id == model.id)
        .where(model.archived_at.is_(None))
        .order_by(last.c.at.desc(), model.id.desc())
        .limit(limit)
    )
    return [PluginConversation(conversation_ref(kind, row), _utc(at)) for row, at in rows.all()]


def _utc(value: datetime) -> datetime:
    # SQLite hands back naive datetimes (stored as UTC).
    return value if value.tzinfo is not None else value.replace(tzinfo=UTC)

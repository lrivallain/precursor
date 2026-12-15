"""Conversations a sub-session can be: lookup by public id, live status, messages."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.models import (
    AgentEventRecord,
    AgentSession,
    Chat,
    Message,
    MessageRole,
    SubSession,
    ToolApproval,
    Topic,
)
from precursor.backend.services import turn_lifecycle, wakeups
from precursor.backend.services.links import app_base_url
from precursor.backend.services.message_links import discussion_path

Kind = Literal["topic", "chat", "agent"]
KINDS: tuple[Kind, ...] = ("chat", "topic", "agent")
Status = Literal["queued", "running", "needs_approval", "blocked", "failed", "cancelled", "idle"]

# ``Message.kind`` of the notice a parent receives about its children.
MESSAGE_KIND_SUB_SESSION = "sub_session"

_AGENT_STATUS: dict[str, Status] = {
    "pending": "running",
    "running": "running",
    "needs_approval": "needs_approval",
    "blocked": "blocked",
    "failed": "failed",
    "cancelled": "cancelled",
    # The app stopped mid-turn: resumable by the user, but over for the parent.
    "interrupted": "failed",
}
# Agents sent a message by public id, and when: ``send_message`` only queues the
# run, which reads as at rest for a few awaits. Until the run rests again (the
# completion seam clears it) or this long, the agent counts as running.
_AGENT_DISPATCH: dict[str, float] = {}
_DISPATCH_GRACE = 120.0


def mark_dispatched(public_id: str) -> None:
    _AGENT_DISPATCH[public_id] = time.monotonic()


def clear_dispatch(public_id: str) -> bool:
    """Forget a dispatch (its run rested); whether there was one."""
    return _AGENT_DISPATCH.pop(public_id, None) is not None


def dispatch_pending(public_id: str) -> bool:
    sent = _AGENT_DISPATCH.get(public_id)
    if sent is None:
        return False
    if time.monotonic() - sent < _DISPATCH_GRACE:
        return True
    del _AGENT_DISPATCH[public_id]
    return False


# A status the child is still working in: no hand-back yet, counts against limits.
BUSY: frozenset[str] = frozenset({"queued", "running"})


class SubSessionError(Exception):
    """A refusal the caller should see as is (limits, busy, bad input)."""


class SubSessionNotFound(SubSessionError):
    """No topic, chat or agent has that public id."""


@dataclass(slots=True)
class Conversation:
    kind: Kind
    id: int
    public_id: str
    title: str
    row: Topic | Chat | AgentSession

    @property
    def url(self) -> str:
        return app_base_url() + discussion_path(self.kind, self.public_id)

    def ref(self) -> dict[str, Any]:
        return {
            "conversation_id": self.public_id,
            "kind": self.kind,
            "title": self.title,
            "url": self.url,
        }


_MODELS: dict[Kind, type[Topic] | type[Chat] | type[AgentSession]] = {
    "topic": Topic,
    "chat": Chat,
    "agent": AgentSession,
}


async def load(session: AsyncSession, public_id: str) -> Conversation | None:
    """The topic, chat or agent a public id names."""
    target = await wakeups.resolve_public_id(session, public_id)
    if target is None:
        return None
    kind, row_id = target
    row: Topic | Chat | AgentSession | None = await session.get(_MODELS[kind], row_id)
    if row is None:
        return None
    return Conversation(kind, row_id, row.public_id, row.title or "", row)


async def require(session: AsyncSession, public_id: str) -> Conversation:
    conv = await load(session, public_id)
    if conv is None:
        raise SubSessionNotFound(f"No topic, chat or agent with id {public_id!r}.")
    return conv


async def lineage(session: AsyncSession, public_id: str) -> SubSession | None:
    return (
        await session.execute(select(SubSession).where(SubSession.child_public_id == public_id))
    ).scalar_one_or_none()


def is_turn_running(kind: Kind, row_id: int) -> bool:
    """A chat or topic turn is generating, was just started, or a starter reserved it."""
    return turn_lifecycle.is_busy(kind, row_id)


async def is_working(session: AsyncSession, conv: Conversation) -> bool:
    """The conversation is in the middle of a turn (or an agent run)."""
    if isinstance(conv.row, AgentSession):
        await session.refresh(conv.row)
        return conv.row.status in ("pending", "running") or dispatch_pending(conv.public_id)
    return is_turn_running(conv.kind, conv.id)


async def has_pending_approval(session: AsyncSession, conv: Conversation) -> bool:
    """A chat or topic turn parked on a tool approval not yet run: unanswered, or
    answered and waiting for the turn to resume."""
    if conv.kind == "agent":
        return False
    return await _has_pending_approval(session, conv)


async def last_decision_at(session: AsyncSession, conv: Conversation) -> datetime | None:
    """When the user last answered one of this chat's or topic's tool approvals."""
    column = ToolApproval.topic_id if conv.kind == "topic" else ToolApproval.chat_id
    found = await session.execute(
        select(func.max(ToolApproval.decided_at)).where(column == conv.id)
    )
    return found.scalar_one_or_none()


async def _has_pending_approval(session: AsyncSession, conv: Conversation) -> bool:
    column = ToolApproval.topic_id if conv.kind == "topic" else ToolApproval.chat_id
    found = await session.execute(
        select(ToolApproval.id).where(column == conv.id, ToolApproval.executed.is_(False)).limit(1)
    )
    return found.first() is not None


async def status_of(session: AsyncSession, conv: Conversation, row: SubSession | None) -> Status:
    if row is not None and row.state == "queued":
        return "queued"
    if isinstance(conv.row, AgentSession):
        status = _AGENT_STATUS.get(conv.row.status, "idle")
        if status != "needs_approval" and dispatch_pending(conv.public_id):
            return "running"
        return status
    if await _has_pending_approval(session, conv):
        return "needs_approval"
    if is_turn_running(conv.kind, conv.id):
        return "running"
    if row is not None and row.outcome in ("failed", "cancelled"):
        return row.outcome  # type: ignore[return-value]
    return "idle"


def _agent_entry(record: AgentEventRecord) -> dict[str, Any] | None:
    try:
        payload = json.loads(record.payload)
    except ValueError:
        return None
    kind = str(payload.get("kind") or "").lower()
    if kind == "assistant_message":
        role = "assistant"
    elif kind in {"user", "user_message", "usermessagedata"}:
        role = "user"
    else:
        return None
    text = payload.get("text") or (payload.get("data") or {}).get("content") or ""
    return {"id": record.id, "role": role, "content": str(text), "at": payload.get("at")}


async def messages_after(
    session: AsyncSession, conv: Conversation, since: int | None, limit: int
) -> list[dict[str, Any]]:
    """User and assistant turns after the ``since`` cursor (a message or event id)."""
    floor = since or 0
    if conv.kind == "agent":
        records = await session.execute(
            select(AgentEventRecord)
            .where(AgentEventRecord.agent_session_id == conv.id, AgentEventRecord.id > floor)
            .order_by(AgentEventRecord.id)
        )
        entries = [e for r in records.scalars() if (e := _agent_entry(r)) is not None]
        return entries[:limit]
    column = Message.topic_id if conv.kind == "topic" else Message.chat_id
    rows = await session.execute(
        select(Message)
        .where(
            column == conv.id,
            Message.id > floor,
            Message.role.in_([MessageRole.USER, MessageRole.ASSISTANT]),
        )
        .order_by(Message.id)
        .limit(limit)
    )
    return [
        {
            "id": m.id,
            "role": m.role.value,
            "content": m.content,
            "at": m.created_at.isoformat() if m.created_at else None,
        }
        for m in rows.scalars()
    ]


#: Agent events read per round when walking back from the newest.
_LATEST_BATCH = 500


async def latest_agent_entries(
    session: AsyncSession, agent_id: int, limit: int
) -> list[dict[str, Any]]:
    """An agent's last ``limit`` user and assistant turns, oldest first.

    Walks back from the newest event in batches, so it reads only what it needs
    (``messages_after`` reads forward from a cursor).
    """
    found: list[dict[str, Any]] = []
    before: int | None = None
    while len(found) < limit:
        query = (
            select(AgentEventRecord)
            .where(AgentEventRecord.agent_session_id == agent_id)
            .order_by(AgentEventRecord.id.desc())
            .limit(_LATEST_BATCH)
        )
        if before is not None:
            query = query.where(AgentEventRecord.id < before)
        batch = list((await session.execute(query)).scalars())
        if not batch:
            break
        found.extend(e for r in batch if (e := _agent_entry(r)) is not None)
        before = batch[-1].id
    return found[:limit][::-1]


async def last_cursor(session: AsyncSession, conv: Conversation) -> int:
    """The id of the conversation's newest message (or agent event); 0 when empty."""
    if conv.kind == "agent":
        found = await session.execute(
            select(AgentEventRecord.id)
            .where(AgentEventRecord.agent_session_id == conv.id)
            .order_by(AgentEventRecord.id.desc())
            .limit(1)
        )
    else:
        column = Message.topic_id if conv.kind == "topic" else Message.chat_id
        found = await session.execute(
            select(Message.id).where(column == conv.id).order_by(Message.id.desc()).limit(1)
        )
    return int(found.scalar_one_or_none() or 0)


async def last_reply(session: AsyncSession, conv: Conversation) -> str:
    """The conversation's latest assistant answer, or ``""``."""
    if isinstance(conv.row, AgentSession):
        if conv.row.result_summary:
            return conv.row.result_summary
        entries = await messages_after(session, conv, None, 10_000)
        replies = [e["content"] for e in entries if e["role"] == "assistant"]
        return replies[-1] if replies else (conv.row.error or "")
    column = Message.topic_id if conv.kind == "topic" else Message.chat_id
    found = await session.execute(
        select(Message.content)
        .where(column == conv.id, Message.role == MessageRole.ASSISTANT)
        .order_by(Message.id.desc())
        .limit(1)
    )
    return found.scalar_one_or_none() or ""

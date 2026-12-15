"""Work done elsewhere in the app that a plugin can find, read, link to and show again.

A plugin assistant (a voice one, say) refers to more than conversations: the
canvases a topic or chat drew, the live sessions the user recorded, a single
message. These helpers give it references to each (``Reference``, shaped like
``ConversationRef``), canvases it can list, search and embed in another
conversation (the ```canvas fence of the existing file, which follows moves),
and a live session's digest, without reaching into the models or the canvas
workspace (``plugin_api``).
"""

from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Literal
from urllib.parse import unquote, urlsplit

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.config import CANVAS_WORKSPACE_SLUG
from precursor.backend.models import (
    AgentSession,
    Chat,
    ConversationArtifact,
    MeetingInsight,
    MeetingSegment,
    MeetingSession,
    Message,
    MessageRole,
    Topic,
    Workspace,
)
from precursor.backend.services import canvases, links
from precursor.backend.services import workspace_redirects as redirects
from precursor.backend.services.canvas_links import artifact_canvases, fence_body
from precursor.backend.services.canvas_text import read_canvas_at
from precursor.backend.services.canvases import CanvasKind
from precursor.backend.services.events import (
    publish_message_changed,
    publish_message_changed_chat,
)
from precursor.backend.services.iq.sources import is_canvas_artifact
from precursor.backend.services.message_links import discussion_path, message_url
from precursor.backend.services.plugin_conversations import (
    ConversationRef,
    PluginConversationError,
)

ReferenceKind = Literal["topic", "chat", "agent", "live", "canvas", "message"]

_FENCE = re.compile(r"^```canvas[ \t]*\n(.*?)\n?```$", re.S)
_EXCERPT = 80


@dataclass(frozen=True)
class Reference:
    """Something in Precursor a plugin can name, link to and open.

    Shaped like ``ConversationRef``, so a plugin shows both the same way.
    ``public_id`` is the stable key ``find_reference`` takes back: a topic's,
    chat's, agent's or message's public id, a live session's slug, a canvas's
    fence body. ``id`` is the row id (0 for a canvas, which is a file).
    ``conversation`` is the topic or chat a message or canvas belongs to.
    """

    kind: ReferenceKind
    id: int
    public_id: str
    title: str
    url: str
    conversation: ConversationRef | None = None


@dataclass(frozen=True)
class CanvasEntry:
    """A canvas wherever it is now, and the conversation that drew it."""

    name: str
    kind: CanvasKind
    title: str
    #: The body of the ```canvas fence that shows it (follows later moves).
    fence: str
    #: The canvas in the Files section, its conversation open beside it.
    url: str
    #: Where the browser loads the file (same origin), for an iframe.
    raw_url: str
    conversation: ConversationRef | None
    updated_at: datetime | None

    @property
    def embed(self) -> str:
        """The ```canvas block that shows it in a message."""
        return canvases.embed_block(self.fence)

    def reference(self) -> Reference:
        return Reference("canvas", 0, self.fence, self.title, self.url, self.conversation)


@dataclass(frozen=True)
class LiveInsight:
    kind: str
    content: str


@dataclass(frozen=True)
class TranscriptLine:
    speaker: str | None
    text: str


@dataclass(frozen=True)
class LiveSessionDigest:
    """What a live session (a recorded meeting) holds, for a plugin to read."""

    ref: Reference
    status: str
    started_at: datetime | None
    ended_at: datetime | None
    summary: str | None
    notes: str
    insights: list[LiveInsight] = field(default_factory=list)
    #: The last transcript lines, oldest first.
    transcript: list[TranscriptLine] = field(default_factory=list)
    transcript_total: int = 0


# --------------------------------------------------------------------------
# conversations
# --------------------------------------------------------------------------
def _conversation(row: Topic | Chat) -> ConversationRef:
    kind: Literal["topic", "chat"] = "topic" if isinstance(row, Topic) else "chat"
    url = links.app_base_url() + discussion_path(kind, row.public_id)
    return ConversationRef(kind, row.id, row.public_id, row.title, url)


async def _topic_or_chat(session: AsyncSession, public_id: str) -> Topic | Chat | None:
    topic: Topic | None = await session.scalar(select(Topic).where(Topic.public_id == public_id))
    if topic is not None:
        return topic
    chat: Chat | None = await session.scalar(select(Chat).where(Chat.public_id == public_id))
    return chat


async def _owner_of(session: AsyncSession, ws: Workspace, path: str) -> Topic | Chat | None:
    """The topic or chat whose assistant wrote the file now at ``ws``/``path``."""
    art = await session.scalar(
        select(ConversationArtifact)
        .where(
            ConversationArtifact.workspace_id == ws.id,
            ConversationArtifact.path == path,
            is_canvas_artifact(),
        )
        .order_by(ConversationArtifact.id)
        .limit(1)
    )
    if art is None:
        return None
    if art.topic_id is not None:
        return await session.get(Topic, art.topic_id)
    return await session.get(Chat, art.chat_id) if art.chat_id is not None else None


# --------------------------------------------------------------------------
# canvases
# --------------------------------------------------------------------------
def _canvas_url(slug: str, path: str, owner: Topic | Chat | None) -> str:
    if isinstance(owner, Topic):
        return links.workspace_file_url(slug, path, topic=owner.public_id)
    return links.workspace_file_url(slug, path, chat=owner.slug if owner else None)


async def _entry(ws: Workspace, path: str, owner: Topic | Chat | None) -> CanvasEntry | None:
    read = await asyncio.to_thread(read_canvas_at, ws, path)
    if read is None:
        return None
    return CanvasEntry(
        name=read.name,
        kind=read.kind,
        title=read.title,
        fence=fence_body(ws.slug, path),
        url=_canvas_url(ws.slug, path, owner),
        raw_url=links.raw_path(ws.slug, path),
        conversation=_conversation(owner) if owner is not None else None,
        updated_at=read.updated_at,
    )


def _parse_fence(value: str) -> tuple[str, str] | None:
    """``(workspace slug, path)`` of a ```canvas block or its body."""
    body = value.strip()
    if found := _FENCE.match(body):
        body = found.group(1).strip()
    if body.startswith("ws:"):
        slug, _, path = body[3:].partition("/")
        return (slug, path) if slug and path else None
    return (CANVAS_WORKSPACE_SLUG, body.lstrip("/")) if "/" in body else None


async def get_canvas(session: AsyncSession, fence: str) -> CanvasEntry | None:
    """The canvas a ```canvas block (or its body) shows, followed to where it is now."""
    at = _parse_fence(fence)
    if at is None or canvases.kind_for(at[1]) is None:
        return None
    found = await redirects.resolve(session, *at)
    if found.status == "missing" or found.workspace is None:
        return None
    # Its conversation folder names it, even moved; else the assistant that wrote it.
    folder = at[1].split("/", 1)[0] if at[0] == CANVAS_WORKSPACE_SLUG else ""
    owner = await _topic_or_chat(session, folder) if canvases.is_conversation_id(folder) else None
    owner = owner or await _owner_of(session, found.workspace, found.path)
    return await _entry(found.workspace, found.path, owner)


async def conversation_canvases(
    session: AsyncSession, conversation_public_id: str
) -> list[CanvasEntry]:
    """The canvases a topic or chat drew, moved ones included, most recent first."""
    from precursor.backend.services import canvas_moves

    owner = await _topic_or_chat(session, conversation_public_id.strip().lower())
    if owner is None:
        raise PluginConversationError(f"No topic or chat with id {conversation_public_id!r}.")
    ws = await _workspace(session, CANVAS_WORKSPACE_SLUG)
    places = [(ws, c.path) for c in canvases.list_canvases(owner.public_id)] if ws else []
    moved = await canvas_moves.moved_canvases(session, owner.public_id)
    places += [(m.workspace, m.path) for m in moved]
    # A canvas renamed in its own folder is both listed there and redirected to.
    unique = {(w.id, path): (w, path) for w, path in places}.values()
    found = [entry for w, path in unique if (entry := await _entry(w, path, owner)) is not None]
    return sorted(found, key=_changed, reverse=True)


def _changed(entry: CanvasEntry) -> datetime:
    return entry.updated_at or datetime.min.replace(tzinfo=UTC)


async def _workspace(session: AsyncSession, slug: str) -> Workspace | None:
    found: Workspace | None = await session.scalar(select(Workspace).where(Workspace.slug == slug))
    return found


async def find_canvases(query: str, limit: int = 8) -> list[CanvasEntry]:
    """Canvases whose title or content matches ``query`` (Precursor IQ), best first."""
    from precursor.backend.db import SessionLocal
    from precursor.backend.services.iq.retrieve import retrieve

    if not query.strip():
        return []
    hits = (await retrieve(query, limit=max(1, limit), per_container=limit, kinds={"canvas"})).hits
    out: dict[str, CanvasEntry] = {}
    async with SessionLocal() as session:
        located = await artifact_canvases(session, [h.source_id for h in hits])
        for hit in hits:
            link = located.get(hit.source_id)
            # One file attached by two conversations is one canvas.
            if link is None or link.fence in out:
                continue
            ws = await _workspace(session, link.slug)
            owner = await _topic_or_chat(session, link.conversation_public_id)
            entry = await _entry(ws, link.path, owner) if ws else None
            if entry is not None:
                out[entry.fence] = entry
    return list(out.values())


async def read_canvas_text(session: AsyncSession, canvas: CanvasEntry | str) -> str:
    """The words a canvas shows (its HTML, SVG or diagram labels as plain text)."""
    fence = canvas.fence if isinstance(canvas, CanvasEntry) else canvas
    at = _parse_fence(fence)
    found = await redirects.resolve(session, *at) if at else None
    read = (
        await asyncio.to_thread(read_canvas_at, found.workspace, found.path)
        if found and found.status != "missing" and found.workspace
        else None
    )
    if read is None:
        raise PluginConversationError("That canvas no longer exists, or is too large to read.")
    return read.text


async def embed_canvas(
    session: AsyncSession, conversation_public_id: str, canvas: CanvasEntry | str, *, text: str = ""
) -> Reference:
    """Show an existing canvas in a topic or chat: an assistant message with its fence.

    ``canvas`` is a ``CanvasEntry`` or a fence (body); ``text`` goes above it.
    The canvas stays where it is: the fence points at it and follows its moves.
    Returns the new message.
    """
    entry = canvas if isinstance(canvas, CanvasEntry) else await get_canvas(session, canvas)
    if entry is None:
        raise PluginConversationError("That canvas no longer exists.")
    owner = await _topic_or_chat(session, conversation_public_id.strip().lower())
    if owner is None:
        raise PluginConversationError(f"No topic or chat with id {conversation_public_id!r}.")
    content = f"{text.strip()}\n\n{entry.embed}" if text.strip() else entry.embed
    where = {"topic_id": owner.id} if isinstance(owner, Topic) else {"chat_id": owner.id}
    message = Message(role=MessageRole.ASSISTANT, content=content, **where)
    session.add(message)
    await session.commit()
    if isinstance(owner, Topic):
        await publish_message_changed(owner.id)
    else:
        await publish_message_changed_chat(owner.id)
    return _message_ref(message, owner)


# --------------------------------------------------------------------------
# live sessions
# --------------------------------------------------------------------------
def _live_ref(live: MeetingSession) -> Reference:
    return Reference("live", live.id, live.slug, live.title, links.live_url(live.slug))


async def _live(session: AsyncSession, live: int | str) -> MeetingSession | None:
    if isinstance(live, int):
        return await session.get(MeetingSession, live)
    row: MeetingSession | None = await session.scalar(
        select(MeetingSession).where(MeetingSession.slug == live.strip())
    )
    return row


async def read_live_session(
    session: AsyncSession, live: int | str, *, transcript_lines: int = 30
) -> LiveSessionDigest | None:
    """A live session's summary, notes, insights and last transcript lines.

    ``live`` is its row id (an IQ hit's ``entity_id``) or its slug (``ref``).
    """
    row = await _live(session, live)
    if row is None:
        return None
    insights = await session.scalars(
        select(MeetingInsight)
        .where(MeetingInsight.session_id == row.id)
        .order_by(MeetingInsight.created_at, MeetingInsight.id)
    )
    segments = await session.scalars(
        select(MeetingSegment)
        .where(MeetingSegment.session_id == row.id)
        .order_by(MeetingSegment.created_at.desc(), MeetingSegment.id.desc())
        .limit(max(0, transcript_lines))
    )
    total = await session.scalar(
        select(func.count()).select_from(MeetingSegment).where(MeetingSegment.session_id == row.id)
    )
    names = row.speaker_names
    return LiveSessionDigest(
        ref=_live_ref(row),
        status=row.status,
        started_at=row.started_at or row.created_at,
        ended_at=row.ended_at,
        summary=row.summary,
        notes=row.notes or "",
        insights=[LiveInsight(i.kind, i.content) for i in insights if (i.content or "").strip()],
        transcript=[
            TranscriptLine(names.get(s.speaker_label or "", s.speaker_label), s.text)
            for s in reversed(list(segments))
        ],
        transcript_total=total or 0,
    )


# --------------------------------------------------------------------------
# references
# --------------------------------------------------------------------------
def _message_ref(message: Message, owner: Topic | Chat) -> Reference:
    kind: Literal["topic", "chat"] = "topic" if isinstance(owner, Topic) else "chat"
    first = " ".join(message.content.split())
    title = first if len(first) <= _EXCERPT else first[: _EXCERPT - 1].rstrip() + "…"
    url = message_url(kind, owner.public_id, message.public_id)
    return Reference("message", message.id, message.public_id, title, url, _conversation(owner))


async def message_reference(session: AsyncSession, public_id: str) -> Reference | None:
    """A topic's or chat's message, with a link that scrolls to it."""
    message = await session.scalar(select(Message).where(Message.public_id == public_id))
    if message is None:
        return None
    owner: Topic | Chat | None = None
    if message.topic_id is not None:
        owner = await session.get(Topic, message.topic_id)
    elif message.chat_id is not None:
        owner = await session.get(Chat, message.chat_id)
    return _message_ref(message, owner) if owner is not None else None


async def _by_public_id(session: AsyncSession, public_id: str) -> Reference | None:
    from precursor.backend.services.sub_sessions.common import load

    conv = await load(session, public_id)
    if conv is not None:
        return Reference(conv.kind, conv.id, conv.public_id, conv.title, conv.url)
    return await message_reference(session, public_id)


async def _by_slug(session: AsyncSession, section: str, slug: str) -> Reference | None:
    row: Topic | Chat | None = None
    if section == "topics":
        row = await session.scalar(select(Topic).where(Topic.slug == slug))
    elif section == "chats":
        row = await session.scalar(select(Chat).where(Chat.slug == slug))
    if row is None:
        return None
    ref = _conversation(row)
    return Reference(ref.kind, ref.id, ref.public_id, ref.title, ref.url)


async def _canvas_ref(session: AsyncSession, fence: str) -> Reference | None:
    entry = await get_canvas(session, fence)
    return entry.reference() if entry else None


async def _agent_by_id(session: AsyncSession, agent_id: int) -> Reference | None:
    """An agent linked by its row id (``/agents/<id>``, an agent without a public id)."""
    agent = await session.get(AgentSession, agent_id)
    if agent is None:
        return None
    if agent.public_id:
        return await _by_public_id(session, agent.public_id)
    return Reference("agent", agent.id, str(agent.id), agent.title, links.agent_url(str(agent.id)))


async def _canvas_at(session: AsyncSession, segs: list[str]) -> Reference | None:
    """``/ws/<slug>/<path>``, or a canvas fence body written with a leading slash."""
    if segs[0] != "ws":
        return await _canvas_ref(session, "/".join(segs))
    return (
        await _canvas_ref(session, fence_body(segs[1], "/".join(segs[2:])))
        if len(segs) > 2
        else None
    )


async def _from_path(session: AsyncSession, path: str, fragment: str) -> Reference | None:
    """A reference from an in-app path (``/live/<slug>``, ``/chats/id/<id>#message=<id>``...)."""
    if fragment.startswith("message="):
        return await message_reference(session, unquote(fragment[8:]))
    segs = [unquote(s) for s in path.strip("/").split("/") if s]
    if len(segs) < 2:
        return None
    head, tail = segs[0], segs[-1]
    if head == "ws" or canvases.is_conversation_id(head):
        return await _canvas_at(session, segs)
    if head == "live":
        return _live_ref(row) if (row := await _live(session, tail)) else None
    if head == "agents" and tail.isdigit():
        return await _agent_by_id(session, int(tail))
    by_id = segs[1] == "id" and canvases.is_conversation_id(tail.lower())
    if head in ("agents", "t") or by_id:
        return await _by_public_id(session, tail.lower())
    return await _by_slug(session, head, tail)


async def find_reference(session: AsyncSession, value: str) -> Reference | None:
    """Whatever ``value`` names: a link the app gave, a public id, a live slug or a canvas fence.

    Takes back any ``Reference.public_id`` or ``url``, a ``ConversationRef``'s,
    an IQ hit's ``url``, a ```canvas block, a message permalink.
    """
    text = (value or "").strip()
    if not text:
        return None
    if text.startswith(("```", "ws:")):
        return await _canvas_ref(session, text)
    if text.startswith(("http://", "https://", "/", "#")):
        parts = urlsplit(text)
        return await _from_path(session, parts.path, parts.fragment)
    if canvases.kind_for(text) is not None:
        return await _canvas_ref(session, text)
    if canvases.is_conversation_id(text.lower()):
        return await _by_public_id(session, text.lower())
    row = await _live(session, text)
    return _live_ref(row) if row is not None else None

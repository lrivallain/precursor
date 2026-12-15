"""Where a canvas is and which conversation drew it, from its artifact row.

A canvas the assistant wrote is a ``ConversationArtifact`` of its topic or chat,
rewritten when the file moves: that row says where the canvas is now (any
workspace) and whose it is. Precursor IQ links its canvas hits through it, and
``plugin_api`` turns them into canvases a plugin can show again.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.config import CANVAS_WORKSPACE_SLUG
from precursor.backend.models import Chat, ConversationArtifact, Topic, Workspace
from precursor.backend.services import links
from precursor.backend.services import workspace_fs as fs
from precursor.backend.services.canvases import CanvasKind, kind_for
from precursor.backend.services.workspace_paths import browse_root


def fence_body(slug: str, path: str) -> str:
    """The ```canvas fence body that shows the canvas at ``slug``/``path``."""
    return path if slug == CANVAS_WORKSPACE_SLUG else f"ws:{slug}/{path}"


@dataclass(frozen=True, slots=True)
class CanvasLink:
    slug: str
    path: str
    kind: CanvasKind
    conversation_kind: Literal["topic", "chat"]
    conversation_id: int
    conversation_public_id: str
    conversation_slug: str
    conversation_title: str

    @property
    def fence(self) -> str:
        return fence_body(self.slug, self.path)

    @property
    def url(self) -> str:
        """The canvas in the Files section, its conversation open beside it."""
        if self.conversation_kind == "topic":
            return links.workspace_file_url(self.slug, self.path, topic=self.conversation_public_id)
        return links.workspace_file_url(self.slug, self.path, chat=self.conversation_slug)


def _is_there(ws: Workspace, path: str) -> bool:
    try:
        return fs.safe_join(browse_root(ws), path).is_file()
    except fs.UnsafePathError:
        return False


async def artifact_canvases(session: AsyncSession, ids: Iterable[int]) -> dict[int, CanvasLink]:
    """The canvases among artifact rows ``ids`` whose file is still there, by row id.

    A file deleted or replaced outside the app keeps its row (and its indexed
    text) until something touches it: it is left out rather than linked.
    """
    wanted = sorted(set(ids))
    if not wanted:
        return {}
    rows = await session.execute(
        select(ConversationArtifact, Workspace, Topic, Chat)
        .join(Workspace, Workspace.id == ConversationArtifact.workspace_id)
        .outerjoin(Topic, Topic.id == ConversationArtifact.topic_id)
        .outerjoin(Chat, Chat.id == ConversationArtifact.chat_id)
        .where(ConversationArtifact.id.in_(wanted))
    )
    found = rows.all()
    # One trip off the event loop for every file check.
    there = await asyncio.to_thread(lambda: [_is_there(ws, art.path) for art, ws, _, _ in found])
    out: dict[int, CanvasLink] = {}
    for (art, ws, topic, chat), present in zip(found, there, strict=True):
        kind = kind_for(art.path)
        owner: Topic | Chat | None = topic or chat
        if kind is None or owner is None or not present:
            continue
        out[art.id] = CanvasLink(
            slug=ws.slug,
            path=art.path,
            kind=kind,
            conversation_kind="topic" if topic is not None else "chat",
            conversation_id=owner.id,
            conversation_public_id=owner.public_id,
            conversation_slug=owner.slug,
            conversation_title=owner.title,
        )
    return out

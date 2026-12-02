"""Follow files that moved: Precursor's own path rows and the redirect table.

When a file moves (to another workspace, or renamed in place through the app),
``apply_moves`` rewrites the rows that hold a live ``(workspace, path)``
(``ConversationArtifact``) and records a ``WorkspaceRedirect`` for everything
that only mentions the old place (message bodies, canvas fences, tool-call
links). ``resolve`` answers where a path is now.

Free of the git stack: the canvas MCP tools use it too.
"""

from __future__ import annotations

import posixpath
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from sqlalchemy import and_, delete, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.models import ConversationArtifact, Workspace, WorkspaceRedirect
from precursor.backend.services import workspace_fs as fs
from precursor.backend.services.workspaces import browse_root

ResolveStatus = Literal["here", "moved", "missing"]


def normalize(path: str) -> str:
    """``/a//./b/`` → ``a/b``: the form redirects and artifacts are stored and matched in.

    Lexical only (``a/../b`` → ``b``); a path that escapes (``../x``) keeps its
    ``..`` for ``safe_join`` to refuse.
    """
    cleaned = posixpath.normpath((path or "").strip() or ".").lstrip("/")
    return "" if cleaned in (".", "") else cleaned


def canonical(root: Path, path: str) -> str:
    """``path`` as ``files_under`` spells it (resolved, relative to ``root``)."""
    return fs.safe_join(root, path).relative_to(root.resolve()).as_posix()


def moved_pairs(files: list[str], src: str, dst: str) -> list[tuple[str, str]]:
    """Where each of ``files`` (all under the canonical ``src``) lands under ``dst``."""
    return [(f, dst + f[len(src) :]) for f in files]


@dataclass(slots=True)
class Resolved:
    status: ResolveStatus
    workspace: Workspace | None
    path: str


def exists_in(ws: Workspace, path: str) -> bool:
    try:
        return fs.safe_join(browse_root(ws), path).exists()
    except fs.UnsafePathError:
        return False


async def redirect_of(
    session: AsyncSession, workspace_id: int, path: str
) -> WorkspaceRedirect | None:
    return (
        await session.execute(
            select(WorkspaceRedirect).where(
                WorkspaceRedirect.src_workspace_id == workspace_id,
                WorkspaceRedirect.src_path == normalize(path),
            )
        )
    ).scalar_one_or_none()


async def resolve_in(session: AsyncSession, ws: Workspace, path: str) -> Resolved:
    """Where ``path`` of ``ws`` is now: here, moved (one hop), or missing."""
    path = normalize(path)
    if exists_in(ws, path):
        return Resolved("here", ws, path)
    row = await redirect_of(session, ws.id, path)
    if row is None:
        return Resolved("missing", ws, path)
    target = await session.get(Workspace, row.dst_workspace_id)
    if target is None:
        return Resolved("missing", ws, path)
    found = exists_in(target, row.dst_path)
    return Resolved("moved" if found else "missing", target, row.dst_path)


async def resolve(session: AsyncSession, slug: str, path: str) -> Resolved:
    ws = (
        await session.execute(select(Workspace).where(Workspace.slug == slug))
    ).scalar_one_or_none()
    if ws is None:
        return Resolved("missing", None, normalize(path))
    return await resolve_in(session, ws, path)


async def apply_moves(
    session: AsyncSession, src_ws_id: int, dst_ws_id: int, pairs: list[tuple[str, str]]
) -> None:
    """Record that each ``(old, new)`` file moved from ``src_ws_id`` to ``dst_ws_id``.

    Doesn't commit: the caller commits with the move, or rolls back.
    """
    for old, new in ((normalize(a), normalize(b)) for a, b in pairs):
        if src_ws_id == dst_ws_id and old == new:
            continue  # A rename onto itself: nothing moved.
        await _rewrite_artifacts(session, src_ws_id, old, dst_ws_id, new)
        # Compress chains: whatever pointed at the old place now points here.
        await session.execute(
            update(WorkspaceRedirect)
            .where(
                WorkspaceRedirect.dst_workspace_id == src_ws_id,
                WorkspaceRedirect.dst_path == old,
            )
            .values(dst_workspace_id=dst_ws_id, dst_path=new)
        )
        # The new place is a real file now: a redirect away from it is stale.
        await session.execute(
            delete(WorkspaceRedirect).where(
                WorkspaceRedirect.src_workspace_id == dst_ws_id,
                WorkspaceRedirect.src_path == new,
            )
        )
        row = await redirect_of(session, src_ws_id, old)
        if row is None:
            session.add(
                WorkspaceRedirect(
                    src_workspace_id=src_ws_id,
                    src_path=old,
                    dst_workspace_id=dst_ws_id,
                    dst_path=new,
                )
            )
        else:
            row.dst_workspace_id, row.dst_path = dst_ws_id, new
    await session.flush()
    # A file moved back where it came from: no loop.
    await session.execute(
        delete(WorkspaceRedirect).where(
            WorkspaceRedirect.src_workspace_id == WorkspaceRedirect.dst_workspace_id,
            WorkspaceRedirect.src_path == WorkspaceRedirect.dst_path,
        )
    )


async def _rewrite_artifacts(
    session: AsyncSession, src_ws_id: int, old: str, dst_ws_id: int, new: str
) -> None:
    rows = (
        await session.execute(
            select(ConversationArtifact).where(
                ConversationArtifact.workspace_id == src_ws_id, ConversationArtifact.path == old
            )
        )
    ).scalars()
    for row in list(rows):
        clash = await session.execute(
            select(ConversationArtifact.id).where(
                ConversationArtifact.id != row.id,
                ConversationArtifact.workspace_id == dst_ws_id,
                ConversationArtifact.path == new,
                or_(
                    and_(
                        ConversationArtifact.topic_id.is_not(None),
                        ConversationArtifact.topic_id == row.topic_id,
                    ),
                    and_(
                        ConversationArtifact.chat_id.is_not(None),
                        ConversationArtifact.chat_id == row.chat_id,
                    ),
                ),
            )
        )
        if clash.first() is not None:
            await session.delete(row)
        else:
            row.workspace_id, row.path = dst_ws_id, new


async def forget_folder(session: AsyncSession, workspace_id: int, folder: str) -> None:
    """Drop the redirects out of ``folder`` (its owner is gone). Doesn't commit."""
    prefix = normalize(folder) + "/"
    await session.execute(
        delete(WorkspaceRedirect).where(
            WorkspaceRedirect.src_workspace_id == workspace_id,
            WorkspaceRedirect.src_path.startswith(prefix, autoescape=True),
        )
    )


async def redirects_from_folder(
    session: AsyncSession, workspace_id: int, folder: str
) -> list[WorkspaceRedirect]:
    prefix = normalize(folder) + "/"
    rows = await session.execute(
        select(WorkspaceRedirect)
        .where(
            WorkspaceRedirect.src_workspace_id == workspace_id,
            WorkspaceRedirect.src_path.startswith(prefix, autoescape=True),
        )
        .order_by(WorkspaceRedirect.id.desc())
    )
    return list(rows.scalars())


async def forget_workspace(session: AsyncSession, workspace_id: int) -> None:
    """A workspace is going: drop the redirects into and out of it. Doesn't commit.

    SQLite doesn't enforce the foreign keys' cascades, and may reuse the id.
    """
    await session.execute(
        delete(WorkspaceRedirect).where(
            or_(
                WorkspaceRedirect.src_workspace_id == workspace_id,
                WorkspaceRedirect.dst_workspace_id == workspace_id,
            )
        )
    )

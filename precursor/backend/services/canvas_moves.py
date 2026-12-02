"""Canvases moved out of their conversation's folder (issue #557).

A canvas moved to another workspace still answers to its name in the
conversation it came from: the canvas tools read and edit it where it is, the
system prompt lists it with its new place, and its saved state sits beside it.
The conversation finds it through the redirects out of its canvas folder.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.config import CANVAS_WORKSPACE_SLUG
from precursor.backend.models import CanvasFolderName, Workspace
from precursor.backend.services import canvases
from precursor.backend.services import workspace_fs as fs
from precursor.backend.services import workspace_redirects as redirects
from precursor.backend.services.canvases import SUFFIXES, CanvasError, CanvasKind
from precursor.backend.services.workspaces import browse_root


@dataclass(slots=True)
class MovedCanvas:
    name: str
    kind: CanvasKind
    workspace: Workspace
    path: str

    @property
    def ref(self) -> str:
        """The ```canvas fence body that shows it where it is now."""
        return f"ws:{self.workspace.slug}/{self.path}"

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "kind": self.kind,
            "workspace_slug": self.workspace.slug,
            "path": self.path,
            "moved": True,
            "embed": canvases.embed_block(self.ref),
        }


async def _canvas_workspace(session: AsyncSession) -> Workspace | None:
    return (
        await session.execute(select(Workspace).where(Workspace.slug == CANVAS_WORKSPACE_SLUG))
    ).scalar_one_or_none()


async def moved_canvases(session: AsyncSession, conversation_id: str) -> list[MovedCanvas]:
    """This conversation's canvases that now live elsewhere (and still exist)."""
    ws = await _canvas_workspace(session)
    if ws is None:
        return []
    found: list[MovedCanvas] = []
    for row in await redirects.redirects_from_folder(session, ws.id, conversation_id):
        file = row.src_path.split("/", 1)[-1]
        kind = canvases.kind_for(file)
        if "/" in file or kind is None:
            continue
        target = await session.get(Workspace, row.dst_workspace_id)
        if target is None or not redirects.exists_in(target, row.dst_path):
            continue
        found.append(MovedCanvas(file[: -len(SUFFIXES[kind])], kind, target, row.dst_path))
    return found


async def locate(session: AsyncSession, conversation_id: str, name: str) -> MovedCanvas | None:
    wanted = canvases.canvas_name(name)
    for moved in await moved_canvases(session, conversation_id):
        if moved.name == wanted:
            return moved
    return None


def read_moved(moved: MovedCanvas) -> str:
    return fs.read_text(browse_root(moved.workspace), moved.path)


def write_moved(moved: MovedCanvas, content: str) -> None:
    if len(content.encode("utf-8")) > canvases.MAX_CANVAS_BYTES:
        raise CanvasError(f"A canvas is limited to {canvases.MAX_CANVAS_BYTES // 1_000_000} MB.")
    fs.write_text(browse_root(moved.workspace), moved.path, content)


async def state_location(session: AsyncSession, slug: str, path: str) -> tuple[Path, str] | None:
    """The root and path of the state beside the canvas ``slug``/``path`` is now."""
    found = await redirects.resolve(session, slug, path)
    if found.status == "missing" or found.workspace is None:
        return None
    rel = canvases.state_rel(found.path)
    return (browse_root(found.workspace), rel) if rel else None


async def state_of(
    session: AsyncSession, conversation_id: str, name: str
) -> tuple[Path, str] | None:
    """Where a conversation's canvas ``name`` keeps its state, moved or not."""
    info = canvases.find_canvas(conversation_id, name)
    if info is not None:
        return canvases.canvas_root(), canvases.state_rel(info.path) or ""
    moved = await locate(session, conversation_id, name)
    if moved is None:
        return None
    rel = canvases.state_rel(moved.path)
    return (browse_root(moved.workspace), rel) if rel else None


async def forget_conversation(session: AsyncSession, conversation_id: str) -> None:
    """A deleted conversation's canvas folder is gone: so are its redirects and name.

    Moved canvases stay where they are.
    """
    if not canvases.is_conversation_id(conversation_id):
        return
    ws = await _canvas_workspace(session)
    if ws is not None:
        await redirects.forget_folder(session, ws.id, conversation_id)
    await session.execute(
        delete(CanvasFolderName).where(CanvasFolderName.folder == conversation_id)
    )
    await session.commit()

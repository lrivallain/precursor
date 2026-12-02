"""What the Files tree shows for canvas folders (issue #556).

A canvas folder is named after its conversation's public id, which tells the
user nothing. Each one gets a display name: the name the user gave it
(``CanvasFolderName``), else its conversation's title, so it follows a rename.
Nothing on disk changes: fences, the canvas tools and ``.state/`` keep the id.
"""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.models import MAX_CANVAS_FOLDER_NAME, CanvasFolderName, Chat, Topic
from precursor.backend.schemas.workspace import FileNode, FolderConversation
from precursor.backend.services import canvases


def is_canvas_folder(node: FileNode) -> bool:
    return node.type == "dir" and canvases.is_conversation_id(node.path)


async def describe_folders(session: AsyncSession, nodes: list[FileNode]) -> None:
    """Fill in each top-level canvas folder's display name and conversation."""
    folders = {n.path: n for n in nodes if is_canvas_folder(n)}
    if not folders:
        return
    ids = list(folders)
    conversations = await _conversations(session, ids)
    names = await _custom_names(session, ids)
    for folder, node in folders.items():
        _describe(node, conversations.get(folder), names.get(folder))


async def folder_node(session: AsyncSession, folder: str) -> FileNode:
    node = FileNode(path=folder, name=folder, type="dir")
    await describe_folders(session, [node])
    return node


async def set_folder_name(session: AsyncSession, folder: str, name: str | None) -> FileNode:
    """Give a canvas folder a display name; an empty one goes back to the title."""
    folder = canvases.check_conversation_id(folder)
    cleaned = " ".join((name or "").split())[:MAX_CANVAS_FOLDER_NAME]
    row = await session.get(CanvasFolderName, folder)
    if not cleaned:
        await session.execute(delete(CanvasFolderName).where(CanvasFolderName.folder == folder))
    elif row is None:
        session.add(CanvasFolderName(folder=folder, name=cleaned))
    else:
        row.name = cleaned
    await session.commit()
    return await folder_node(session, folder)


def _describe(node: FileNode, conversation: FolderConversation | None, custom: str | None) -> None:
    node.conversation = conversation
    node.custom_name = custom is not None
    node.display_name = custom or (conversation.title if conversation else None)
    if conversation is not None:
        kind = "Topic" if conversation.kind == "topic" else "Chat"
        node.label = f"{kind}: {conversation.title}"


async def _conversations(session: AsyncSession, ids: list[str]) -> dict[str, FolderConversation]:
    found: dict[str, FolderConversation] = {}
    for model, kind in ((Topic, "topic"), (Chat, "chat")):
        rows = await session.execute(
            select(model.public_id, model.id, model.title).where(model.public_id.in_(ids))
        )
        for public_id, row_id, title in rows:
            found[public_id] = FolderConversation(kind=kind, id=row_id, title=title)
    return found


async def _custom_names(session: AsyncSession, ids: list[str]) -> dict[str, str]:
    rows = await session.execute(
        select(CanvasFolderName.folder, CanvasFolderName.name).where(
            CanvasFolderName.folder.in_(ids)
        )
    )
    return dict(rows.tuples().all())

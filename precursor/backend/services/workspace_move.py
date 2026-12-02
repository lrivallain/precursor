"""Move a file or folder to another workspace (issue #557).

A real move: the source goes. Precursor's own rows follow it and everything
that only mentions the old place resolves through a redirect
(``workspace_redirects``). An interactive canvas's saved state moves with it.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.config import CANVAS_WORKSPACE_SLUG, get_settings
from precursor.backend.models import CanvasFolderName, Chat, ConversationArtifact, Topic, Workspace
from precursor.backend.schemas.workspace import FileNode
from precursor.backend.services import canvases
from precursor.backend.services import workspace_fs as fs
from precursor.backend.services import workspace_git as git
from precursor.backend.services import workspace_redirects as redirects
from precursor.backend.services.turn_lifecycle import running_turns
from precursor.backend.services.workspaces import browse_root, workspace_root

# Bounds one move, so its transaction (one redirect per file) stays small.
MAX_MOVE_FILES = 500


class MoveError(Exception):
    """A move was refused; the message is safe to show the user."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status


@dataclass(slots=True)
class MoveResult:
    node: FileNode
    workspace: Workspace
    moved: int


async def move(
    session: AsyncSession, src_ws: Workspace, src_path: str, dst_ws: Workspace, dst_path: str
) -> MoveResult:
    src_path, dst_path = redirects.normalize(src_path), redirects.normalize(dst_path)
    src_root, dst_root = browse_root(src_ws), browse_root(dst_ws)
    files, is_dir = _check_paths(src_root, src_path, dst_ws, dst_root, dst_path)
    # ``files`` are spelled canonically: so are the paths the pairs are cut from.
    src_path = redirects.canonical(src_root, src_path)
    dst_path = redirects.canonical(dst_root, dst_path)
    await _refuse_conflicts(dst_ws)
    await _refuse_running(session, src_ws, src_path, files)
    pairs = redirects.moved_pairs(files, src_path, dst_path)
    state = None if is_dir else _state_pair(src_root, src_path, dst_root, dst_path)
    _disk_move(src_root, src_path, dst_root, dst_path)
    if state is not None:
        _move_state(src_root, src_path, dst_root, dst_path, state)
        pairs.append(state)
    try:
        await redirects.apply_moves(session, src_ws.id, dst_ws.id, pairs)
        await _drop_folder_name(session, src_ws, src_path)
        await session.commit()
    except Exception:
        await session.rollback()
        fs.move_across(dst_root, dst_path, src_root, src_path)
        if state is not None:
            fs.move_across(dst_root, state[1], src_root, state[0])
        raise
    name = dst_path.rsplit("/", 1)[-1]
    node = FileNode(path=dst_path, name=name, type="dir" if is_dir else "file")
    return MoveResult(node=node, workspace=dst_ws, moved=len(pairs))


def _check_paths(
    src_root: Path, src_path: str, dst_ws: Workspace, dst_root: Path, dst_path: str
) -> tuple[list[str], bool]:
    if not src_path or not dst_path:
        raise MoveError(400, "Give the file to move and where it goes.")
    if dst_ws.slug == CANVAS_WORKSPACE_SLUG:
        raise MoveError(400, "Files can't be moved into the Canvas workspace.")
    try:
        src, dst = fs.safe_join(src_root, src_path), fs.safe_join(dst_root, dst_path)
    except fs.UnsafePathError as exc:
        raise MoveError(400, str(exc)) from exc
    if not src.exists():
        raise MoveError(404, "File not found")
    _refuse_link(src_root, src_path)
    if dst.exists():
        raise MoveError(409, "A file or folder already exists at the destination")
    if _touches_definitions(src) or _touches_definitions(dst):
        raise MoveError(409, "Agent and workflow definition files can't be moved here.")
    files = fs.files_under(src_root, src_path)
    if len(files) > MAX_MOVE_FILES:
        raise MoveError(400, f"A move is limited to {MAX_MOVE_FILES} files.")
    return files, src.is_dir()


def _refuse_link(root: Path, path: str) -> None:
    """A symlink stands for its target: moving it would move the target and leave
    the link dangling, so it isn't moved at all."""
    if (root / redirects.normalize(path)).is_symlink():
        raise MoveError(400, "A link can't be moved; move the file it points to.")


def _touches_definitions(path: Path) -> bool:
    defs = Path(get_settings().definitions_dir).resolve()
    return path == defs or defs in path.parents or path in defs.parents


async def _refuse_conflicts(ws: Workspace) -> None:
    if ws.kind != "git":
        return
    try:
        status = await git.status(workspace_root(ws), ws.subdir)
    except git.GitError:
        return
    if any(f.conflicted for f in status.files):
        raise MoveError(409, "The target workspace has unresolved conflicts; resolve them first.")


async def _refuse_running(
    session: AsyncSession, src_ws: Workspace, src_path: str, files: list[str]
) -> None:
    running = set(running_turns())
    if not running:
        return
    users: set[tuple[str, int]] = set()
    rows = await session.execute(
        select(ConversationArtifact.topic_id, ConversationArtifact.chat_id).where(
            ConversationArtifact.workspace_id == src_ws.id, ConversationArtifact.path.in_(files)
        )
    )
    for topic_id, chat_id in rows:
        users.add(("topic", topic_id) if topic_id is not None else ("chat", chat_id))
    if src_ws.slug == CANVAS_WORKSPACE_SLUG:
        users |= await _owner(session, src_path.split("/", 1)[0])
    if users & running:
        raise MoveError(
            409, "A reply is being written in a conversation using this file; wait for it to end."
        )


async def _owner(session: AsyncSession, public_id: str) -> set[tuple[str, int]]:
    found: set[tuple[str, int]] = set()
    for model, kind in ((Topic, "topic"), (Chat, "chat")):
        for (row_id,) in await session.execute(
            select(model.id).where(model.public_id == public_id)
        ):
            found.add((kind, row_id))
    return found


def _state_pair(
    src_root: Path, src_path: str, dst_root: Path, dst_path: str
) -> tuple[str, str] | None:
    src_state, dst_state = canvases.state_rel(src_path), canvases.state_rel(dst_path)
    if src_state is None or dst_state is None:
        return None
    try:
        if not fs.safe_join(src_root, src_state).is_file():
            return None
        if fs.safe_join(dst_root, dst_state).exists():
            raise MoveError(409, "The canvas's saved state would replace one at the destination.")
    except fs.UnsafePathError:
        return None
    return src_state, dst_state


def _move_state(
    src_root: Path, src_path: str, dst_root: Path, dst_path: str, state: tuple[str, str]
) -> None:
    """Move a canvas's state after the canvas; put the canvas back if that fails."""
    try:
        _disk_move(src_root, state[0], dst_root, state[1])
    except (MoveError, OSError):
        fs.move_across(dst_root, dst_path, src_root, src_path)
        raise


def rename_in_place(root: Path, src: str, dst: str) -> tuple[list[tuple[str, str]], bool]:
    """Rename within one workspace; a single canvas's saved state follows it.

    Returns the ``(old, new)`` file pairs and whether it's a folder. Raises
    ``MoveError``, or the ``workspace_fs.rename`` errors.
    """
    _refuse_link(root, src)
    files = fs.files_under(root, src)
    src, dst = redirects.canonical(root, src), redirects.canonical(root, dst)
    is_dir = fs.safe_join(root, src).is_dir()
    state = None if is_dir else _state_pair(root, src, root, dst)
    fs.rename(root, src, dst)
    pairs = redirects.moved_pairs(files, src, dst)
    if state is not None:
        _move_state(root, src, root, dst, state)
        pairs.append(state)
    return pairs, is_dir


def _disk_move(src_root: Path, src_path: str, dst_root: Path, dst_path: str) -> None:
    try:
        fs.move_across(src_root, src_path, dst_root, dst_path)
    except fs.UnsafePathError as exc:
        raise MoveError(400, str(exc)) from exc
    except FileNotFoundError as exc:
        raise MoveError(404, "File not found") from exc
    except FileExistsError as exc:
        raise MoveError(409, "A file or folder already exists at the destination") from exc


async def _drop_folder_name(session: AsyncSession, src_ws: Workspace, src_path: str) -> None:
    """A whole canvas folder left: its display name became a real folder name."""
    if src_ws.slug == CANVAS_WORKSPACE_SLUG and canvases.is_conversation_id(src_path):
        await session.execute(delete(CanvasFolderName).where(CanvasFolderName.folder == src_path))

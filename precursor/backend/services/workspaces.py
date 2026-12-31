"""Workspace lifecycle shared by the REST router and the ``precursor`` MCP server.

Kept free of router imports so the stdio MCP subprocess can create a workspace
without pulling in the LLM stack.
"""

from __future__ import annotations

import asyncio
import shutil
from pathlib import Path
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.clock import utcnow
from precursor.backend.config import (
    CANVAS_WORKSPACE_SLUG,
    DEFINITIONS_WORKSPACE_SLUG,
    get_settings,
)
from precursor.backend.models import Workspace
from precursor.backend.services import workspace_git as git
from precursor.backend.services.github_auth import resolve_github_token
from precursor.backend.services.slugs import slugify
from precursor.backend.services.workspace_paths import browse_root as browse_root
from precursor.backend.services.workspace_paths import workspace_root as workspace_root

# ``precursor`` MCP tools that only read workspace trees, and those that change
# them (or create a workspace). Shared by the nested-turn tool filter and the
# agent permission carve-out.
WORKSPACE_READ_TOOLS = frozenset({"list_workspaces", "list_workspace_files", "read_workspace_file"})
WORKSPACE_WRITE_TOOLS = frozenset(
    {"create_workspace", "create_workspace_file", "write_workspace_file", "create_workspace_folder"}
)
# The canvas tools: they read and write only in the Canvas workspace, under an
# existing conversation's folder (``services/canvases.py``).
CANVAS_READ_TOOLS = frozenset({"canvas_guide", "list_canvases", "read_canvas"})
CANVAS_WRITE_TOOLS = frozenset({"write_canvas", "edit_canvas"})
# What a turn nobody drives (scheduler, wakeup, ``post_message``, a plugin's
# ``ask_assistant``, a sub-session) keeps of the ``precursor`` server (a resume after an
# approval keeps only this set). Never the whole server: a turn that could call
# ``post_message`` would recurse. Files and canvases can't.
HEADLESS_PRECURSOR_TOOLS = (
    WORKSPACE_READ_TOOLS | WORKSPACE_WRITE_TOOLS | CANVAS_READ_TOOLS | CANVAS_WRITE_TOOLS
)


class WorkspaceError(Exception):
    """A workspace couldn't be created; the message is safe to show the caller."""


_RESERVED_SLUGS = frozenset({DEFINITIONS_WORKSPACE_SLUG, CANVAS_WORKSPACE_SLUG})


async def allocate_slug(session: AsyncSession, base: str) -> str:
    base = base or "workspace"
    candidate = base
    n = 2
    while True:
        existing = (
            await session.execute(select(Workspace.id).where(Workspace.slug == candidate))
        ).first()
        # The built-in workspaces' slugs are kept for them, even while they
        # don't exist yet.
        if existing is None and candidate not in _RESERVED_SLUGS:
            return candidate
        candidate = f"{base}-{n}"
        n += 1


async def create_workspace(
    session: AsyncSession,
    *,
    name: str,
    kind: Literal["git", "local"] = "git",
    repo_url: str | None = None,
    branch: str = "main",
    subdir: str | None = None,
    slug: str | None = None,
) -> Workspace:
    """Create a workspace row and its on-disk tree (empty folder, or a clone)."""
    is_local = kind == "local"
    if not is_local and not (repo_url or "").strip():
        raise WorkspaceError("A repository URL is required for a git workspace.")
    if not is_local and not git.git_available():
        raise WorkspaceError(
            "git is not installed on the server — install it to use git workspaces."
        )

    ws = Workspace(
        name=name,
        slug=await allocate_slug(session, slugify(slug or name)),
        kind="local" if is_local else "git",
        repo_url=None if is_local else (repo_url or "").strip(),
        branch=branch.strip() or "main",
        subdir=(subdir or "").strip() or None,
    )
    session.add(ws)
    await session.commit()
    await session.refresh(ws)

    dest = workspace_root(ws)
    if is_local:
        # A local workspace is just an empty folder we own under workspaces_dir.
        dest.mkdir(parents=True, exist_ok=True)
    else:
        # Clone inline. On failure, keep the row so the user can retry via re-clone.
        token = await resolve_github_token(session)
        try:
            if dest.exists():
                shutil.rmtree(dest, ignore_errors=True)
            await git.clone(ws.repo_url or "", dest, ws.branch, token)
        except git.GitError as exc:
            raise WorkspaceError(str(exc)) from exc

    ws.cloned_at = utcnow()
    ws.last_synced_at = ws.cloned_at
    await session.commit()
    await session.refresh(ws)
    return ws


def _overlaps_data_dir(folder: Path) -> bool:
    data = Path(get_settings().data_dir).resolve()
    return folder == data or data in folder.parents or folder in data.parents


def check_attachable(raw: str) -> Path:
    """The folder ``raw`` names, if it may become a workspace; else ``WorkspaceError``.

    It must be an existing directory given as an absolute path, and must not
    overlap Precursor's data directory (its own workspaces, database, blobs).
    """
    text = (raw or "").strip()
    if not text:
        raise WorkspaceError("A folder path is required.")
    given = Path(text).expanduser()
    if not given.is_absolute():
        raise WorkspaceError("Give the folder's absolute path.")
    folder = given.resolve()
    if not folder.is_dir():
        raise WorkspaceError(f"No folder at {folder}.")
    if folder == Path(folder.anchor):
        raise WorkspaceError("The filesystem root can't be a workspace.")
    if _overlaps_data_dir(folder):
        raise WorkspaceError("This folder overlaps Precursor's data directory.")
    return folder


async def _toplevel(folder: Path) -> Path | None:
    """Root of the git repository holding ``folder``; None outside one."""
    proc = await asyncio.create_subprocess_exec(
        "git", "rev-parse", "--show-toplevel", cwd=folder, env=git.git_env(),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
    )  # fmt: skip
    out, _ = await proc.communicate()
    text = out.decode(errors="replace").strip()
    return Path(text).resolve() if proc.returncode == 0 and text else None


async def _repo_of(folder: Path) -> tuple[Path, str | None] | None:
    """The git repository holding ``folder``: its root and the folder within it.

    None when ``folder`` is in no repository (or git is missing), and when the
    repository's root would reach into Precursor's data directory.
    """
    if not git.git_available():
        return None
    root = await _toplevel(folder)
    if root is None or _overlaps_data_dir(root):
        return None
    inside = folder.relative_to(root).as_posix()
    return root, (None if inside == "." else inside)


async def _placement(folder: Path) -> tuple[Path, str | None, str | None]:
    """Where a workspace on ``folder`` sits: its root, its subdir and its git branch.

    A folder inside a git repository is rooted at the repository and scoped to
    the folder, on its checked-out branch; any other folder is its own root,
    with no branch.
    """
    repo = await _repo_of(folder)
    if repo is None:
        return folder, None, None
    root, subdir = repo
    return root, subdir, (await git.current_branch(root)) or "main"


async def _ensure_free(
    session: AsyncSession, root: Path, subdir: str | None, *, but: int | None = None
) -> None:
    same_scope = Workspace.subdir == subdir if subdir else Workspace.subdir.is_(None)
    query = select(Workspace.id).where(Workspace.path == str(root), same_scope)
    if but is not None:
        query = query.where(Workspace.id != but)
    if (await session.execute(query)).first() is not None:
        raise WorkspaceError("This folder is already a workspace.")


async def attach_folder(session: AsyncSession, *, path: str, name: str | None = None) -> Workspace:
    """Make an existing folder a workspace, in place. Its files are never moved or deleted.

    A folder inside a git repository becomes a git workspace on its checked-out
    branch, rooted at the repository and scoped to the folder; any other folder
    a local one.
    """
    folder = check_attachable(path)
    root, subdir, branch = await _placement(folder)
    await _ensure_free(session, root, subdir)
    label = (name or "").strip() or folder.name
    now = utcnow()
    ws = Workspace(
        name=label,
        slug=await allocate_slug(session, slugify(label)),
        kind="git" if branch else "local",
        branch=branch or "main",
        subdir=subdir,
        path=str(root),
        cloned_at=now,
        last_synced_at=now,
    )
    session.add(ws)
    await session.commit()
    await session.refresh(ws)
    return ws


async def relocate_folder(session: AsyncSession, ws: Workspace, *, path: str) -> Workspace:
    """Point an attached workspace at another folder, keeping its id, slug and links.

    For a folder that moved (another disk, a renamed folder, a restore on
    another machine). The new folder is checked as when attaching, and the
    workspace becomes a git or a local one by what it finds there.
    """
    if not ws.path:
        raise WorkspaceError("Only a workspace on an existing folder can change folders.")
    folder = check_attachable(path)
    root, subdir, branch = await _placement(folder)
    await _ensure_free(session, root, subdir, but=ws.id)
    ws.path = str(root)
    ws.subdir = subdir
    ws.kind = "git" if branch else "local"
    ws.branch = branch or ws.branch
    await session.commit()
    await session.refresh(ws)
    return ws

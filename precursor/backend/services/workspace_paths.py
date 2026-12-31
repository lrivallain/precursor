"""Where a workspace's files live on disk.

Imports nothing but settings, so the stdio MCP servers (cmd runner, draw.io)
can share it without the git or LLM stack.
"""

from __future__ import annotations

from pathlib import Path, PurePath

from precursor.backend.config import get_settings
from precursor.backend.models import Workspace

# This system's path flavour (``PureWindowsPath`` on Windows); tests swap it to
# check another system's rules on any runner.
_NATIVE: type[PurePath] = PurePath


def local_folder(raw: str) -> Path | None:
    """A stored folder path as a folder of this machine, or None for another system's.

    A backup restored on another machine keeps the paths of the one that made
    it. On Windows, ``/Users/me/Backups`` from a Mac has no drive: ``Path``
    takes it as drive-relative and finds it on the current drive whenever a
    folder of that name happens to be there. Only a path that is absolute here
    (after ``~``) names a folder of this machine.
    """
    # Verbatim: a folder name may end in a space; callers trim what users type.
    path = Path(raw).expanduser()
    return path if _NATIVE(str(path)).is_absolute() else None


def _nowhere(ws: Workspace) -> Path:
    # Under a file, so it exists nowhere and nothing can create it: every "is the
    # folder there?" check reports the workspace missing, and a write fails
    # instead of landing in a folder of this machine nobody chose.
    return Path(__file__) / "foreign-folder" / ws.slug


def workspace_root(ws: Workspace) -> Path:
    """Repository working-copy root: an attached folder, or ``workspaces_dir/<slug>``."""
    if ws.path:
        return local_folder(ws.path) or _nowhere(ws)
    return Path(get_settings().workspaces_dir) / ws.slug


def browse_root(ws: Workspace) -> Path:
    """File-browser root (repo root, or the configured subdir within it)."""
    root = workspace_root(ws)
    if ws.subdir:
        return root / ws.subdir.strip("/")
    return root

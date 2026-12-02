"""Where a workspace's files live on disk.

Imports nothing but settings, so the stdio MCP servers (cmd runner, draw.io)
can share it without the git or LLM stack.
"""

from __future__ import annotations

from pathlib import Path

from precursor.backend.config import get_settings
from precursor.backend.models import Workspace


def workspace_root(ws: Workspace) -> Path:
    """Repository working-copy root: an attached folder, or ``workspaces_dir/<slug>``."""
    if ws.path:
        return Path(ws.path)
    return Path(get_settings().workspaces_dir) / ws.slug


def browse_root(ws: Workspace) -> Path:
    """File-browser root (repo root, or the configured subdir within it)."""
    root = workspace_root(ws)
    if ws.subdir:
        return root / ws.subdir.strip("/")
    return root

"""Workspace Pydantic schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class WorkspaceCreate(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    # "git" requires repo_url; "local" creates an empty on-disk folder.
    kind: Literal["git", "local"] = "git"
    repo_url: str | None = Field(default=None, max_length=1024)
    branch: str = Field(default="main", min_length=1, max_length=255)
    subdir: str | None = None
    # Optional explicit slug; derived from the name when omitted.
    slug: str | None = Field(default=None, min_length=1, max_length=255)


class WorkspaceAttach(BaseModel):
    """Make an existing folder on this machine a workspace, in place."""

    # Absolute path of the folder; ``~`` is expanded.
    path: str = Field(min_length=1, max_length=4096)
    # Defaults to the folder's name. A folder inside a git repository is scoped
    # to itself within that repository; no subdir to give.
    name: str | None = Field(default=None, max_length=255)


class WorkspaceRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    slug: str
    # Plain ``str``: a row with an unexpected kind must not break the listing.
    kind: str = "git"
    repo_url: str | None = None
    branch: str
    subdir: str | None = None
    # An attached existing folder (removing the workspace leaves it on disk);
    # null for a folder Precursor created.
    path: str | None = None
    # Attached folders only: whether the folder backup zips it.
    backup_enabled: bool = False
    # Attached folders only, in the list: no folder at ``path`` on this machine
    # (moved, renamed, or a restore from another machine). Change it with
    # ``POST /api/workspaces/{id}/relocate``.
    folder_missing: bool = False
    cloned_at: datetime | None = None
    last_synced_at: datetime | None = None
    # Holds the agent and workflow definition files (the built-in "Agents &
    # workflows" workspace, or the one PRECURSOR_DEFINITIONS_WORKSPACE names).
    hosts_definitions: bool = False
    # The built-in "Canvas" workspace, holding every conversation's canvases.
    hosts_canvases: bool = False
    created_at: datetime
    updated_at: datetime


class WorkspaceFolderChange(BaseModel):
    """Point an attached workspace at another folder; its id and links stay."""

    # Absolute path of the folder; ``~`` is expanded.
    path: str = Field(min_length=1, max_length=4096)


class WorkspaceUpdate(BaseModel):
    backup_enabled: bool | None = None


class FolderConversation(BaseModel):
    """The conversation a canvas folder belongs to."""

    kind: Literal["topic", "chat"]
    id: int
    title: str


class FileNode(BaseModel):
    """A file or directory in the working tree (relative to the workspace root)."""

    path: str
    name: str
    type: Literal["file", "dir"]
    # A display name for the folder, when it stands for something (a canvas
    # folder is named after its conversation's id; this is its title).
    label: str | None = None
    # Canvas folders only: what the tree shows instead of the id (the name the
    # user gave it, else its conversation's title), and that conversation.
    display_name: str | None = None
    custom_name: bool = False
    conversation: FolderConversation | None = None


class FileContent(BaseModel):
    path: str
    content: str


class FileWrite(BaseModel):
    content: str


class FileCreate(BaseModel):
    path: str = Field(min_length=1)
    content: str = ""


class FolderCreate(BaseModel):
    path: str = Field(min_length=1)


class FileRename(BaseModel):
    """Rename/move a file or folder. ``new_path`` is a full relative path."""

    path: str = Field(min_length=1)
    new_path: str = Field(min_length=1)


class FileMove(BaseModel):
    """Move a file or folder to another workspace (or elsewhere in this one)."""

    path: str = Field(min_length=1)
    target_workspace_id: int
    # Full relative path in the target workspace, the moved item's name included.
    target_path: str = Field(min_length=1)


class FileMoveResult(BaseModel):
    node: FileNode
    workspace_id: int
    slug: str
    # Files moved, a canvas's saved state included.
    moved: int


class ResolvedPath(BaseModel):
    """Where a workspace path is now: here, moved (followed once), or missing.

    For ``missing``, the workspace and path are the last known place.
    """

    status: Literal["here", "moved", "missing"]
    workspace_id: int | None = None
    slug: str | None = None
    path: str


class CommitRequest(BaseModel):
    message: str = Field(min_length=1, max_length=2000)
    # When provided, only these paths are staged and committed; otherwise all
    # changes are committed (backward-compatible default).
    paths: list[str] | None = None


class FileDiff(BaseModel):
    path: str
    diff: str
    binary: bool = False


class FileVersions(BaseModel):
    """Both sides of one file's diff (``null`` where the file doesn't exist)."""

    path: str
    original: str | None = None
    modified: str | None = None
    binary: bool = False
    # Either side is over the size limit: no content is sent.
    too_large: bool = False


class LocalPath(BaseModel):
    # Absolute filesystem path of the workspace's working copy on the server.
    path: str


class GitFileStatus(BaseModel):
    # Relative to the repository root.
    path: str
    # Two-letter porcelain code, e.g. " M", "??", "A ", "UU".
    code: str
    # A rename's previous path.
    orig_path: str | None = None
    # Unmerged: git stopped on a conflict in this file.
    conflicted: bool = False
    # Relative to the workspace's subdir, as the file browser lists it; null
    # when the file is outside the subdir. Equal to ``path`` without a subdir.
    browse_path: str | None = None


class GitStatus(BaseModel):
    # The checked-out branch; "HEAD" when detached.
    branch: str
    # The commit checked out; None before the first commit.
    head: str | None = None
    detached: bool = False
    # The branch it tracks on origin, e.g. "origin/main"; None while it isn't
    # published (tracking a local branch doesn't count).
    upstream: str | None = None
    # Commits ahead/behind the upstream branch (None when no upstream).
    ahead: int | None = None
    behind: int | None = None
    # True when there are uncommitted changes in the working tree.
    dirty: bool = False
    # A merge is in progress (stopped on conflicts).
    merging: bool = False
    files: list[GitFileStatus] = Field(default_factory=list)


class GitCommit(BaseModel):
    sha: str
    short_sha: str
    author: str
    # Author date, ISO 8601 with the author's offset.
    date: str
    subject: str
    # More than one: a merge.
    parents: list[str] = Field(default_factory=list)


class GitLog(BaseModel):
    commits: list[GitCommit] = Field(default_factory=list)
    # Another page follows (ask with ``skip`` = commits seen so far).
    has_more: bool = False


class GitCommitFile(BaseModel):
    # A (added), M, D, R (renamed), C (copied), T (type changed).
    status: str
    path: str
    orig_path: str | None = None


class GitCommitDetail(GitCommit):
    # The message after its subject line.
    body: str = ""
    # What ``files`` are compared with: the first parent (for a merge too);
    # null for a root commit, whose files are all added.
    parent: str | None = None
    files: list[GitCommitFile] = Field(default_factory=list)


class GitBranch(BaseModel):
    name: str
    # Its upstream on origin (published); None while unpublished.
    upstream: str | None = None


class GitBranches(BaseModel):
    # The checked-out branch; None on a detached HEAD.
    current: str | None = None
    local: list[GitBranch] = Field(default_factory=list)
    # Branch names on origin (whether or not they exist locally).
    remote: list[str] = Field(default_factory=list)
    # Why the remote's branches couldn't be listed (offline, auth…).
    remote_error: str | None = None


class BranchRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)


class GitConflict(BaseModel):
    """A conflicted file's three versions (null when that side has none)."""

    path: str
    # both_modified, both_added, deleted_by_us, deleted_by_them, added_by_us,
    # added_by_them, both_deleted.
    kind: str
    base: str | None = None
    ours: str | None = None
    theirs: str | None = None
    # Whether each side exists at all (the text is null when binary too).
    has_base: bool = False
    has_ours: bool = False
    has_theirs: bool = False
    binary: bool = False
    too_large: bool = False


class ResolveRequest(BaseModel):
    path: str
    # Keep one side's version (or its deletion); without it, the file as edited.
    side: Literal["ours", "theirs"] | None = None


class GitActionResult(BaseModel):
    ok: bool
    # Human-readable summary or the captured git stderr/stdout on failure.
    detail: str = ""
    # When a fast-forward pull failed because of divergence/conflicts, this is
    # set so the UI can show the "resolve with the git CLI" help.
    needs_manual_merge: bool = False
    local_path: str | None = None
    status: GitStatus | None = None

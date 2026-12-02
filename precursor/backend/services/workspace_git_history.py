"""A workspace repository's history: pages of its log and one commit's files.

Split from ``workspace_git`` (which runs git for it) to keep that module's
sync, branch and merge operations within the size limit.
"""

from __future__ import annotations

from pathlib import Path

from precursor.backend.schemas.workspace import GitCommit, GitCommitDetail, GitCommitFile, GitLog
from precursor.backend.services.workspace_git import (
    GitError,
    GitNotFound,
    _git,
    _run_git,
    check_path,
    check_rev,
)

MAX_LOG_PAGE = 100
# Fields of one commit, split on the unit separator (never in names/subjects).
_LOG_FORMAT = "%H%x1f%h%x1f%an%x1f%aI%x1f%P%x1f%s"


def _commit(fields: list[str]) -> GitCommit:
    sha, short, author, date, parents, subject = fields[:6]
    return GitCommit(
        sha=sha,
        short_sha=short,
        author=author,
        date=date,
        subject=subject,
        parents=parents.split(),
    )


async def log(path: Path, *, limit: int = 50, skip: int = 0, rel: str | None = None) -> GitLog:
    """A page of the checked-out branch's history, newest first.

    With ``rel``, only the commits that touched that file, following it across
    renames.
    """
    limit = max(1, min(limit, MAX_LOG_PAGE))
    skip = max(0, skip)
    args = ["log", f"--format={_LOG_FORMAT}", "-z", f"--max-count={limit + 1}", f"--skip={skip}"]
    if rel:
        args += ["--follow", "--", check_path(rel)]
    code, out, err = await _run_git(args, cwd=path)
    if code != 0:
        if "does not have any commits" in err:
            return GitLog()
        raise GitError(f"git log failed: {err.strip()}", stderr=err)
    commits = [_commit(entry.split("\x1f")) for entry in out.split("\0") if entry.strip()]
    return GitLog(commits=commits[:limit], has_more=len(commits) > limit)


async def commit_detail(path: Path, rev: str) -> GitCommitDetail:
    """One commit: its message and the files it changed against its first parent."""
    rev = check_rev(rev)
    code, sha, _err = await _run_git(
        ["rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"], cwd=path
    )
    if code != 0 or not sha.strip():
        raise GitNotFound(f"No commit {rev!r} in this repository")
    sha = sha.strip()
    out = await _git(
        ["show", "-s", "-z", f"--format={_LOG_FORMAT}%x1f%b", sha],
        cwd=path,
        what="git show failed",
    )
    fields = out.rstrip("\0").split("\x1f")
    commit = _commit(fields)
    body = fields[6].strip() if len(fields) > 6 else ""
    parent = commit.parents[0] if commit.parents else None
    # A merge is compared with its first parent, like `git show --first-parent`;
    # a root commit with nothing (every file added).
    args = ["diff-tree", "-r", "-z", "-M", "--name-status", "--no-commit-id"]
    args += [parent, sha] if parent else ["--root", sha]
    raw = (await _git(args, cwd=path, what="git diff-tree failed")).split("\0")
    files: list[GitCommitFile] = []
    i = 0
    while i < len(raw) and raw[i]:
        status = raw[i]
        if status[0] in "RC":
            files.append(GitCommitFile(status=status[0], orig_path=raw[i + 1], path=raw[i + 2]))
            i += 3
        else:
            files.append(GitCommitFile(status=status[0], path=raw[i + 1]))
            i += 2
    return GitCommitDetail(**commit.model_dump(), body=body, parent=parent, files=files)

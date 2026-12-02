"""Git errors, and the checks a path, branch name or revision from a request
passes before it reaches git. ``workspace_git`` re-exports them.
"""

from __future__ import annotations

import re
from pathlib import PurePosixPath


class GitError(RuntimeError):
    def __init__(self, message: str, *, stderr: str = "") -> None:
        super().__init__(message)
        self.stderr = stderr


class GitInputError(GitError):
    """A path, branch name or revision from a request that git must not see."""


class GitNotFound(GitError):
    """A well-formed revision this repository doesn't have."""


class GitRefused(GitError):
    """An operation that would lose work or can't run in the current state."""


# --- Input checks ---------------------------------------------------------------


_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


def check_path(rel: str) -> str:
    """A working-tree path relative to the repository root, normalised.

    Checked on its text rather than resolved: git addresses the path itself (a
    symlink, a deleted file), and it refuses to follow a symlinked directory.
    """
    text = rel or ""
    # Refused, not stripped: a name must reach git spelled as it was sent.
    if not text or text != text.strip() or _CONTROL.search(text) or "\\" in text:
        raise GitInputError(f"Invalid path: {rel!r}")
    pure = PurePosixPath(text)
    if pure.is_absolute() or re.match(r"^[A-Za-z]:", text):
        raise GitInputError(f"Path '{rel}' must be relative to the repository")
    parts = [p for p in pure.parts if p != "."]
    if not parts or ".." in parts:
        raise GitInputError(f"Path '{rel}' escapes the repository")
    if any(p.lower() == ".git" for p in parts):
        raise GitInputError(f"Path '{rel}' is not accessible")
    return "/".join(parts)


_REF_FORBIDDEN = re.compile(r"[\x00-\x20\x7f~^:?*\[\\]")


def check_branch(name: str) -> str:
    """A branch name git would accept (``git check-ref-format --branch``).

    Also refuses a leading ``-`` (an option to git) and ``HEAD``.
    """
    # Not stripped: whitespace and control characters are refused below.
    branch = name or ""
    if (
        not branch
        or branch.startswith("-")
        or branch == "HEAD"
        or branch == "@"
        or _REF_FORBIDDEN.search(branch)
        or ".." in branch
        or "@{" in branch
        or "//" in branch
        or branch.startswith("/")
        or branch.endswith(("/", "."))
        or any(part.startswith(".") or part.endswith(".lock") for part in branch.split("/"))
    ):
        raise GitInputError(f"Invalid branch name: {name!r}")
    return branch


_SHA = re.compile(r"[0-9a-f]{4,64}")


def check_rev(rev: str) -> str:
    """``HEAD`` or an abbreviated/full commit id; nothing git could read as more."""
    value = rev or ""
    if value == "HEAD" or _SHA.fullmatch(value):
        return value
    raise GitInputError(f"Invalid revision: {rev!r}")

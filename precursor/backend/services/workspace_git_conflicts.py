"""Resolving a merge's conflicts in a workspace repository: each conflicted
file's sides, keeping one or the edited result, then completing or aborting.

Split from ``workspace_git`` (which runs git and starts the merge) to keep
that module within the size limit.
"""

from __future__ import annotations

import re
from pathlib import Path

from precursor.backend.schemas.workspace import GitConflict
from precursor.backend.services import workspace_fs as fs
from precursor.backend.services.workspace_git import (
    _MERGE_CONFIG,
    MAX_DIFF_BYTES,
    GitError,
    GitInputError,
    GitNotFound,
    GitRefused,
    _git,
    _names,
    _run_git,
    _run_git_bytes,
    _text,
    _TooLarge,
    check_path,
    status,
)

# Lines git writes around a conflict (``merge.conflictStyle=merge``).
_OPEN = re.compile(r"<{7}(\s|$)")
_SEPARATOR = re.compile(r"={7}\s*$")
_CLOSE = re.compile(r">{7}(\s|$)")

_CONFLICT_KINDS = {
    "UU": "both_modified",
    "AA": "both_added",
    "DU": "deleted_by_us",
    "UD": "deleted_by_them",
    "AU": "added_by_us",
    "UA": "added_by_them",
    "DD": "both_deleted",
}


async def _stage(path: Path, stage: int, rel: str) -> bytes | None:
    spec = f":{stage}:{rel}"
    code, out, _err = await _run_git(["cat-file", "-s", spec], cwd=path)
    if code != 0:
        return None
    if int(out.strip() or 0) > MAX_DIFF_BYTES:
        raise _TooLarge
    code, data, err = await _run_git_bytes(["cat-file", "blob", spec], cwd=path)
    if code != 0:
        raise GitError(f"Could not read {spec}: {err.strip()}")
    return data


async def conflict(path: Path, rel: str) -> GitConflict:
    """One conflicted file: its kind and the base / ours / theirs versions.

    Each side may be absent: add/add has no base, delete/modify lacks one side.
    Binary or over 2 MB: flagged, without contents.
    """
    rel = check_path(rel)
    entry = next((f for f in (await status(path)).files if f.path == rel and f.conflicted), None)
    if entry is None:
        raise GitNotFound(f"{rel} has no conflict")
    kind = _CONFLICT_KINDS.get(entry.code, "both_modified")
    try:
        base, ours, theirs = [await _stage(path, n, rel) for n in (1, 2, 3)]
    except _TooLarge:
        return GitConflict(path=rel, kind=kind, too_large=True)
    present = {
        "has_base": base is not None,
        "has_ours": ours is not None,
        "has_theirs": theirs is not None,
    }
    try:
        return GitConflict(
            path=rel, kind=kind, base=_text(base), ours=_text(ours), theirs=_text(theirs), **present
        )
    except UnicodeDecodeError:
        return GitConflict(path=rel, kind=kind, binary=True, **present)


def conflict_marker_lines(text: str) -> list[int]:
    """1-based lines that are conflict markers, the way the editor reads blocks.

    ``<<<<<<<`` and ``>>>>>>>`` always count (a stray one is a leftover); a
    ``=======`` line only inside an open block, so a Markdown heading underlined
    with seven ``=`` isn't mistaken for one.
    """
    found: list[int] = []
    open_block = False
    for number, line in enumerate(text.splitlines(), start=1):
        if _OPEN.match(line):
            found.append(number)
            open_block = True
        elif _CLOSE.match(line):
            found.append(number)
            open_block = False
        elif open_block and _SEPARATOR.match(line):
            found.append(number)
    return found


async def resolve(path: Path, rel: str, side: str | None = None) -> None:
    """Mark a conflicted file resolved.

    Without ``side``: as it is in the working copy, which must hold no conflict
    marker any more. With ``ours`` / ``theirs``: that side's version, or the
    file's deletion when that side deleted it.
    """
    rel = check_path(rel)
    if side not in (None, "ours", "theirs"):
        raise GitInputError(f"Invalid side: {side!r}")
    entry = next((f for f in (await status(path)).files if f.path == rel), None)
    if entry is None or not entry.conflicted:
        raise GitRefused(f"{rel} has no conflict to resolve.")
    if side is None:
        target = fs.safe_join(path, rel)
        if target.is_file():
            try:
                lines = conflict_marker_lines(target.read_text(encoding="utf-8"))
            except UnicodeDecodeError:
                raise GitRefused(
                    f"{rel} is binary: keep one side (ours or theirs) instead."
                ) from None
            if lines:
                shown = ", ".join(str(n) for n in lines[:6])
                raise GitRefused(
                    f"Conflict markers remain in {rel} (line {shown}). "
                    "Resolve them and save before marking it resolved."
                )
        await _git(["add", "-A", "--", rel], cwd=path, what=f"Could not resolve {rel}")
        return
    stage = 2 if side == "ours" else 3
    code, _out, _err = await _run_git(["cat-file", "-e", f":{stage}:{rel}"], cwd=path)
    if code == 0:
        await _git(["checkout", f"--{side}", "--", rel], cwd=path, what=f"Could not keep {side}")
        await _git(["add", "--", rel], cwd=path, what=f"Could not resolve {rel}")
    else:
        # That side deleted the file.
        await _git(["rm", "--quiet", "--", rel], cwd=path, what=f"Could not resolve {rel}")


async def complete_merge(path: Path) -> str:
    """Commit the merge once no file is conflicted any more."""
    st = await status(path)
    if not st.merging:
        raise GitRefused("No merge is in progress.")
    left = [f.path for f in st.files if f.conflicted]
    if left:
        raise GitRefused(f"Resolve every conflict first: {_names(left)}.")
    out = await _git(
        [*_MERGE_CONFIG, "commit", "--no-edit"], cwd=path, what="Could not complete the merge"
    )
    return out.strip() or "Merge completed."


async def abort_merge(path: Path) -> None:
    """Put the branch and files back as they were before the merge."""
    if not (await status(path)).merging:
        raise GitRefused("No merge is in progress.")
    await _git(["merge", "--abort"], cwd=path, what="Could not abort the merge")

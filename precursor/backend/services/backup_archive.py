"""Zip a folder for the folder backup (``services/backup``).

One helper archives the definitions folder, the canvases and each local
workspace. Files over a size cap, files a ``.gitignore`` in the tree excludes and
``.git/`` are left out and counted, so the last-run detail can say what the
archive does not hold.
"""

from __future__ import annotations

import logging
import os
import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

# How many skipped paths the detail names; the rest are only counted.
_SAMPLE = 5


@dataclass
class ArchiveStats:
    files: int = 0
    bytes: int = 0  # size of the zip on disk
    too_large: list[str] = field(default_factory=list)
    ignored: int = 0
    unreadable: list[str] = field(default_factory=list)

    @property
    def skipped(self) -> int:
        return len(self.too_large) + self.ignored + len(self.unreadable)


@dataclass(frozen=True)
class _Rule:
    base: str  # posix dir of the .gitignore holding the rule, "" for the root
    regex: re.Pattern[str]
    negate: bool
    dir_only: bool


def _translate(pattern: str) -> str:
    """A gitignore glob as a regex over a ``/``-separated path.

    ``*`` and ``?`` stay inside one path segment; ``**`` crosses them.
    """
    out: list[str] = []
    i = 0
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
            continue
        if pattern.startswith("/**", i) and i + 3 == len(pattern):
            out.append("/.*")
            break
        if c == "*":
            j = i
            while j < len(pattern) and pattern[j] == "*":
                j += 1
            out.append(".*" if j - i > 1 else "[^/]*")
            i = j
            continue
        if c == "?":
            out.append("[^/]")
        elif c == "[":
            end = pattern.find("]", i + 2)
            if end == -1:
                out.append(re.escape(c))
            else:
                body = pattern[i + 1 : end]
                body = "^" + body[1:] if body[:1] == "!" else body
                out.append("[" + body.replace("\\", "\\\\") + "]")
                i = end
        elif c == "\\" and i + 1 < len(pattern):
            i += 1
            out.append(re.escape(pattern[i]))
        else:
            out.append(re.escape(c))
        i += 1
    return "".join(out)


def _parse_gitignore(text: str, base: str) -> list[_Rule]:
    rules = []
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line or line.startswith("#"):
            continue
        negate = line.startswith("!")
        line = line[1:] if negate else line
        dir_only = line.endswith("/")
        line = line.rstrip("/")
        # A slash at the start or inside the pattern anchors it to the .gitignore's folder.
        anchored = "/" in line
        line = line.lstrip("/")
        if not line:
            continue
        body = _translate(line)
        regex = re.compile(("^" if anchored else "^(?:.*/)?") + body + "$")
        rules.append(_Rule(base, regex, negate, dir_only))
    return rules


def _matches(rule: _Rule, rel: str, is_dir: bool) -> bool:
    if rule.dir_only and not is_dir:
        return False
    if rule.base:
        if not rel.startswith(rule.base + "/"):
            return False
        rel = rel[len(rule.base) + 1 :]
    return rule.regex.match(rel) is not None


def _is_ignored(rules: list[_Rule], rel: str, is_dir: bool) -> bool:
    ignored = False
    for rule in rules:
        if _matches(rule, rel, is_dir):
            ignored = not rule.negate
    return ignored


def _is_link(path: Path) -> bool:
    """A symlink, or an NTFS junction (``is_symlink`` is false for those)."""
    return path.is_symlink() or os.path.isjunction(path)


def _collect(
    src: Path, honour_gitignore: bool, stats: ArchiveStats, exclude: Path | None
) -> list[Path]:
    """Files to store, in a stable order; skipped ones are recorded in ``stats``."""
    rules: list[_Rule] = []
    keep: list[Path] = []

    def walk(folder: Path, rel_dir: str) -> None:
        if honour_gitignore:
            gi = folder / ".gitignore"
            # Unreadable: raise (the folder's archive fails and is reported)
            # rather than copy files its exclusions would have kept out.
            if gi.is_file() and not gi.is_symlink():
                rules.extend(_parse_gitignore(gi.read_text("utf-8", "replace"), rel_dir))
        try:
            entries = sorted(folder.iterdir(), key=lambda p: p.name)
        except OSError:
            stats.unreadable.append(rel_dir or ".")
            return
        for path in entries:
            if _is_link(path) or (exclude is not None and path.resolve() == exclude):
                continue
            rel = f"{rel_dir}/{path.name}" if rel_dir else path.name
            if path.is_dir():
                if path.name == ".git":
                    continue
                if honour_gitignore and _is_ignored(rules, rel, True):
                    stats.ignored += 1
                    continue
                walk(path, rel)
            elif path.is_file():
                if honour_gitignore and _is_ignored(rules, rel, False):
                    stats.ignored += 1
                else:
                    keep.append(path)

    walk(src, "")
    return keep


def archive_folder(
    src: Path,
    dest: Path,
    *,
    max_file_bytes: int | None = None,
    honour_gitignore: bool = False,
    exclude: Path | None = None,
) -> ArchiveStats:
    """Zip ``src`` into ``dest``; returns what was stored and what was skipped.

    Written to a ``.tmp`` sibling and renamed so a sync client or a crash never
    leaves a half-written ``.zip`` that retention would count as a good archive.
    A file that vanishes or can't be read mid-run is skipped, not fatal.
    ``exclude`` is a folder left out (the backup folder itself, when it sits inside
    ``src``, so a run never zips the previous archives).
    """
    stats = ArchiveStats()
    tmp = dest.with_name(dest.name + ".tmp")
    try:
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as zf:
            for path in _collect(
                src, honour_gitignore, stats, exclude.resolve() if exclude else None
            ):
                rel = path.relative_to(src).as_posix()
                try:
                    if max_file_bytes is not None and path.stat().st_size > max_file_bytes:
                        stats.too_large.append(rel)
                        continue
                    zf.write(path, rel)
                except OSError:
                    stats.unreadable.append(rel)
                    continue
                stats.files += 1
        tmp.replace(dest)
        stats.bytes = dest.stat().st_size
    finally:
        tmp.unlink(missing_ok=True)
    return stats


def prune_archives(dir_: Path, prefix: str, retention: int) -> None:
    """Keep the newest ``retention`` ``<prefix>-*.zip`` archives, delete the rest."""
    archives = sorted(
        (p for p in dir_.glob(f"{prefix}-*.zip") if p.is_file()),
        key=lambda p: p.name,
        reverse=True,
    )
    for stale in archives[retention:]:
        try:
            stale.unlink()
        except OSError:  # pragma: no cover - defensive
            logger.warning("Failed to prune old archive %s", stale, exc_info=True)


def describe(label: str, stats: ArchiveStats) -> str:
    """One sentence for the last-run detail."""
    mb = stats.bytes / (1024 * 1024)
    size = f"{mb:.1f} MB" if mb >= 1 else f"{stats.bytes // 1024} KB"
    text = f"{label} archived ({stats.files} files, {size})"
    if stats.skipped:
        parts = []
        if stats.too_large:
            names = ", ".join(stats.too_large[:_SAMPLE])
            more = len(stats.too_large) - _SAMPLE
            parts.append(
                f"{len(stats.too_large)} over the size limit ({names}"
                + (f", +{more} more" if more > 0 else "")
                + ")"
            )
        if stats.ignored:
            parts.append(f"{stats.ignored} excluded by .gitignore")
        if stats.unreadable:
            parts.append(f"{len(stats.unreadable)} unreadable")
        text += "; skipped " + ", ".join(parts)
    return text + "."

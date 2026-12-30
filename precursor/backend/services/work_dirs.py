"""Working folders for the processes Precursor starts.

An installed Precursor runs in its data directory (``supervisor.working_dir``),
so anything it spawns without a directory of its own writes its relative files
next to ``precursor.db``. Agents and third-party stdio MCP servers get one under
``<data_dir>/work`` instead:

* ``work/agents/<agent public id>``: an agent's Copilot session (its shell);
* ``work/mcp/<server name>``: a stdio MCP server, in the app and in agents.

Python module servers of core and plugins (``python -m <module>``, run with the
app's environment) keep the app's directory: in the ``default`` instance they
read ``.env`` and the relative defaults (``./precursor.db`` in a checkout) from
it.

:func:`prune_work_dirs` bounds the agents' side: it removes the folders of
deleted agents a week after it first finds them gone, and in the others
whatever nobody created or modified for ``work_dir_retention_days``. MCP folders are left alone, since a server may keep
its state there.
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import os
import re
import shutil
import stat
import sys
import threading
import time
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy import select

from precursor.backend.config import Settings, get_settings
from precursor.backend.db import SessionLocal
from precursor.backend.models import AgentRun, AgentSession
from precursor.backend.services.agent_event_retention import LIVE_STATUSES
from precursor.backend.services.retention_sweep import SessionFactory
from precursor.backend.services.sweep_result import SweepResult

logger = logging.getLogger(__name__)

WORK_DIR = "work"
_AGENTS = "agents"
_MCP = "mcp"
_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")
# Device names Windows refuses as a file name, whatever the extension.
_RESERVED = {"con", "prn", "aux", "nul"} | {f"{d}{n}" for d in ("com", "lpt") for n in range(10)}


def work_root(settings: Settings | None = None) -> Path:
    """``<data_dir>/work``, the parent of every working folder."""
    return Path((settings or get_settings()).data_dir).resolve() / WORK_DIR


def folder_name(name: str) -> str:
    """``name`` as one safe path segment (a server name may hold ``/`` or ``:``)."""
    cleaned = _UNSAFE.sub("_", name).strip("._") or "_"
    # Windows reads a device name before the first dot, so prefix, never suffix.
    return f"_{cleaned}" if cleaned.split(".")[0].lower() in _RESERVED else cleaned


def runs_in_app_dir(builtin: bool, command: str | None, args: Sequence[str]) -> bool:
    """Whether a stdio server is a module of core or a plugin, run by this Python.

    Those reach the app's database and settings like the app does, so they keep
    its directory. User servers are never ``builtin``.
    """
    return builtin and command == sys.executable and list(args[:1]) == ["-m"]


def _ensure(path: Path) -> Path | None:
    # A folder that can't be made must not stop the agent or the server: it then
    # inherits the app's directory, as it did before.
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        logger.warning("could not create working folder %s: %s", path, exc)
        return None
    return path


def agent_work_dir(public_id: str, settings: Settings | None = None) -> Path | None:
    """The working folder of the agent ``public_id``, created if needed.

    Keyed by the public id, which is never reused, unlike a SQLite row id: a new
    agent must not open in a deleted one's leftovers.
    """
    return _ensure(work_root(settings) / _AGENTS / folder_name(public_id))


def mcp_folder_name(server: str) -> str:
    """A folder name no other server name maps to.

    ``folder_name`` alone folds ``a/b``, ``a:b`` and ``a_b`` (and ``Foo`` and
    ``foo`` on a case-insensitive disk) together; a server may keep its state in
    its folder, so a short hash of the exact name keeps them apart.
    """
    digest = hashlib.sha256(server.encode()).hexdigest()[:8]
    return f"{folder_name(server)}-{digest}"


def mcp_work_dir(server: str, settings: Settings | None = None) -> Path | None:
    """The working folder of the stdio MCP server ``server``, created if needed."""
    return _ensure(work_root(settings) / _MCP / mcp_folder_name(server))


def stdio_cwd(server: str, builtin: bool, command: str | None, args: Sequence[str]) -> Path | None:
    """Where to start a stdio server: ``None`` keeps the app's own directory."""
    return None if runs_in_app_dir(builtin, command, args) else mcp_work_dir(server)


# ------------------------------------------------- agents vs. the sweep

# The sweep runs in a worker thread; an agent's turn starts on the event loop.
# ``_guard`` (held only briefly, never while deleting) orders the two:
# * a turn waits while the sweep is clearing its folder, then records when it
#   opened it (``_opened``), and holds a reservation (``_active``) until its
#   run's live status is committed, which a later sweep reads;
# * the sweep skips a folder that is reserved or was opened since it read the
#   database, and marks the one it clears (``_sweeping``).
_guard = threading.Lock()
_opened: dict[str, float] = {}
_active: dict[str, int] = {}
_sweeping: set[str] = set()


async def _wait_then(name: str, reserve: bool) -> None:
    while True:
        with _guard:
            if name not in _sweeping:
                _opened[name] = time.time()
                if reserve:
                    _active[name] = _active.get(name, 0) + 1
                return
        await asyncio.sleep(0.1)


async def claim_agent_dir(public_id: str) -> None:
    """Call before an agent uses its folder: a sweep planned earlier leaves it alone."""
    await _wait_then(folder_name(public_id), reserve=False)


@asynccontextmanager
async def agent_dir_in_use(public_id: str) -> AsyncIterator[None]:
    """Hold an agent's folder from a turn's setup until its live status is committed.

    Until then the database still shows the run idle, so a claim alone would
    not stop a sweep planned during the setup.
    """
    name = folder_name(public_id)
    await _wait_then(name, reserve=True)
    try:
        yield
    finally:
        with _guard:
            left = _active.get(name, 0) - 1
            if left > 0:
                _active[name] = left
            else:
                _active.pop(name, None)
            # A sweep that read the database before the commit skips it too.
            _opened[name] = time.time()


def _begin_sweep(name: str, since: float) -> bool:
    with _guard:
        if name in _active or _opened.get(name, 0.0) >= since:
            return False
        _sweeping.add(name)
        return True


def _end_sweep(name: str) -> None:
    with _guard:
        _sweeping.discard(name)


# --------------------------------------------------------------------- sweep


def _is_link(path: Path) -> bool:
    # Links and Windows junctions are never followed: one may point at the data
    # dir, whose files the sweep must never reach.
    return path.is_symlink() or os.path.isjunction(path)


def _real_dir(path: Path) -> bool:
    try:
        return stat.S_ISDIR(path.lstat().st_mode) and not _is_link(path)
    except OSError:
        return False


def _age(st: os.stat_result) -> float:
    # Extraction and npm keep old mtimes; creation / inode-change time is when
    # the file actually arrived here.
    return max(st.st_mtime, st.st_ctime, getattr(st, "st_birthtime", 0.0))


@dataclass
class _Tree:
    files: int = 0
    size: int = 0
    newest: float = 0.0


def _measure(path: Path) -> _Tree:
    """Files under ``path`` (itself included), their size and newest age; no links."""
    tree = _Tree()
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            st = current.lstat()
        except OSError:
            continue
        tree.newest = max(tree.newest, _age(st))
        if _is_link(current):
            continue
        if stat.S_ISDIR(st.st_mode):
            try:
                stack.extend(current.iterdir())
            except OSError:
                continue
        else:
            tree.files += 1
            tree.size += st.st_size
    return tree


def _clear_readonly(func: Callable[..., Any], path: str, _exc: BaseException) -> None:
    # Git's object files are read-only on Windows, which ``rmtree`` can't delete.
    # Elsewhere the mode of the entry isn't what blocks a delete: leave it.
    if os.name != "nt" or func not in (os.unlink, os.rmdir) or _is_link(Path(path)):
        return
    try:
        os.chmod(path, stat.S_IWRITE)
        func(path)
    except Exception:
        logger.debug("could not remove %s", path, exc_info=True)


def _remove(path: Path, dry_run: bool) -> SweepResult:
    """Delete ``path`` (a file or a real folder); report what actually went."""
    before = _measure(path)
    if dry_run:
        return SweepResult(rows=before.files, bytes=before.size)
    if _real_dir(path):
        shutil.rmtree(path, onexc=_clear_readonly)
    else:
        try:
            path.unlink()
        except PermissionError as exc:
            _clear_readonly(os.unlink, str(path), exc)  # a no-op off Windows
        except OSError:
            pass
    after = _measure(path) if os.path.lexists(path) else _Tree()
    return SweepResult(rows=before.files - after.files, bytes=max(before.size - after.size, 0))


def _drop_stale_entries(folder: Path, cutoff: float, dry_run: bool) -> SweepResult:
    """Remove each top-level entry of ``folder`` whose newest file is older than ``cutoff``.

    Whole entries, so a ``node_modules`` or a git clone goes at once or not at
    all. ``folder`` itself stays: a process may have it as its working directory.
    """
    result = SweepResult()
    try:
        entries = list(folder.iterdir())
    except OSError:
        return result
    for entry in entries:
        if _is_link(entry):
            continue
        if _measure(entry).newest < cutoff:
            result += _remove(entry, dry_run)
    return result


# A folder whose agent isn't in the database waits this long after the sweep
# first saw it so, whatever its files' age: the app may have been started once
# on another database. The first sighting is a marker file in the folder (it
# survives a restart); it goes again if the agent turns up.
_ORPHAN_GRACE_DAYS = 7
_ORPHAN_MARKER = ".precursor-orphaned"


def _orphaned_since(folder: Path, dry_run: bool) -> float | None:
    """When ``folder`` was first seen orphaned; marks it now on the first sighting."""
    marker = folder / _ORPHAN_MARKER
    try:
        return marker.lstat().st_mtime
    except FileNotFoundError:
        pass
    except OSError:
        return None
    if not dry_run:
        try:
            marker.touch()
        except OSError:
            return None
    return time.time()


def _forget_orphaned(folder: Path) -> None:
    with contextlib.suppress(OSError):
        (folder / _ORPHAN_MARKER).unlink()


@dataclass(frozen=True)
class _Plan:
    started: float  # when the database was read
    orphans: list[Path]  # folders of agents that no longer exist
    known: list[Path]  # folders of agents in the database, busy or not
    idle: list[Path]  # folders of agents with no run in progress
    cutoff: float | None  # entries untouched since then are removed
    orphan_cutoff: float  # orphans first seen before then are removed


def _agent_folders(agents_dir: Path) -> dict[str, Path]:
    if not _real_dir(agents_dir):
        return {}
    try:
        return {p.name: p for p in agents_dir.iterdir() if _real_dir(p)}
    except OSError:
        return {}


async def _plan(root: Path, retention_days: int, session_factory: SessionFactory) -> _Plan:
    now = time.time()
    folders = _agent_folders(root / _AGENTS)
    known: set[str] = set()
    busy: set[str] = set()
    if folders:
        async with session_factory() as session:
            rows = await session.execute(select(AgentSession.public_id))
            known = {folder_name(str(pid)) for pid in rows.scalars()}
            # Any run, not the agent's mirror of its *current* one: an older run
            # (another workflow's step) may still be at work in the folder.
            rows = await session.execute(
                select(AgentSession.public_id)
                .join(AgentRun, AgentRun.agent_id == AgentSession.id)
                .where(AgentRun.status.in_(LIVE_STATUSES))
            )
            busy = {folder_name(str(pid)) for pid in rows.scalars()}
    return _Plan(
        started=now,
        orphans=[folder for name, folder in folders.items() if name not in known],
        known=[folder for name, folder in folders.items() if name in known],
        idle=[folder for name, folder in folders.items() if name in known and name not in busy],
        cutoff=now - retention_days * 86_400 if retention_days > 0 else None,
        orphan_cutoff=now - _ORPHAN_GRACE_DAYS * 86_400,
    )


def _sweep_folder(folder: Path, plan: _Plan, dry_run: bool, *, whole: bool) -> SweepResult:
    if not _begin_sweep(folder.name, plan.started):
        return SweepResult()  # an agent turn opened it since the plan
    try:
        if whole:
            return _remove(folder, dry_run)
        assert plan.cutoff is not None
        return _drop_stale_entries(folder, plan.cutoff, dry_run)
    finally:
        _end_sweep(folder.name)


def _apply(plan: _Plan, dry_run: bool) -> SweepResult:
    result = SweepResult()
    for folder in plan.orphans:
        since = _orphaned_since(folder, dry_run)
        if since is not None and since < plan.orphan_cutoff:
            result += _sweep_folder(folder, plan, dry_run, whole=True)
    if not dry_run:  # a preview changes nothing, markers included
        for folder in plan.known:
            _forget_orphaned(folder)
    if plan.cutoff is not None:
        for folder in plan.idle:
            result += _sweep_folder(folder, plan, dry_run, whole=False)
    return result


async def prune_work_dirs(
    *,
    retention_days: int | None = None,
    dry_run: bool = False,
    session_factory: SessionFactory = SessionLocal,
    settings: Settings | None = None,
) -> SweepResult:
    """Remove deleted agents' folders and what idle agents left alone.

    ``rows`` counts the files removed, ``bytes`` their size. A running agent's
    folder is left alone, and so are MCP servers' folders.
    """
    settings = settings or get_settings()
    root = work_root(settings)
    if not _real_dir(root):
        return SweepResult()
    days = settings.work_dir_retention_days if retention_days is None else retention_days
    plan = await _plan(root, days, session_factory)
    result = await asyncio.to_thread(_apply, plan, dry_run)
    if result.rows and not dry_run:
        logger.info("work folders: removed %d files (%d bytes)", result.rows, result.bytes)
    return result

"""Folder backup of the SQLite database, blob store, definitions, canvases and local workspaces.

The user points Settings → Backup at a plain directory — typically one synced by
a cloud client such as OneDrive, Dropbox or iCloud Drive — and the app copies a
consistent snapshot there on a daily cadence (see ``services/backup_ticker``).

Why *to* a synced folder rather than running the live DB *in* one: SQLite keeps
the database file open with WAL sidecars while the app runs, and a sync client
copying those mid-write can corrupt them. A backup instead writes a self-
contained snapshot the client can safely upload. Layout under ``<backup_dir>``::

    blobs/<sha[0:2]>/<sha[2:4]>/<sha256>   # incremental mirror of the blob store
    db/precursor-YYYYMMDD-HHMMSS.db        # dated consistent DB snapshots
    definitions/definitions-YYYYMMDD-HHMMSS.zip  # dated archives of the definitions
    canvas/canvas-YYYYMMDD-HHMMSS.zip            # dated archives of the conversation canvases
    workspaces/<slug>/workspace-<slug>-YYYYMMDD-HHMMSS.zip  # one set per local workspace

Blobs are content-addressed and immutable, so the mirror only ever *adds* files
(a repeat run skips everything already there) and is never pruned — keeping
supersets of every blob a past snapshot might reference. DB snapshots are made
with SQLite ``VACUUM INTO``, which reads a consistent image even while the app
is writing, and the newest ``backup_retention`` of them are kept.

The definitions folder (the built-in **Definitions** workspace by default) is
plain mutable files that live outside the DB, so each run zips it into one dated
archive — a single file is friendlier to sync clients than thousands of small
ones — and the same retention applies.

Canvases and local-folder workspaces are zipped the same way (``backup_archive``),
with a size cap per file and ``.gitignore`` honoured. Git workspaces are left out:
their remote is the backup. An attached folder is zipped only when its workspace
asks for it.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.clock import utcnow
from precursor.backend.config import CANVAS_WORKSPACE_SLUG, get_settings
from precursor.backend.db import SessionLocal
from precursor.backend.models import Workspace
from precursor.backend.services import backup_archive
from precursor.backend.services.app_settings import _get_db_value
from precursor.backend.services.canvases import canvas_root
from precursor.backend.services.loop_lock import LoopLock
from precursor.backend.services.workspace_paths import local_folder, workspace_root

logger = logging.getLogger(__name__)

# Retention clamp bounds — a bad value can't wedge the sweep.
_MIN_RETENTION, _MAX_RETENTION = 1, 3650

# Factory defaults. Backups are configured entirely in Settings → Backup, so
# these are the starting point rather than an env-level knob: an env twin would
# be a second, undiscoverable way to set what the UI already owns.
DEFAULT_ENABLED = False
DEFAULT_DIR = ""
DEFAULT_RETENTION = 7
# On for a new install. A migration stores `false` for installs that already
# back up, so an upgrade doesn't make their backups bigger.
DEFAULT_CANVASES = True
DEFAULT_LOCAL_WORKSPACES = True
DEFAULT_MAX_FILE_MB = 50
_MIN_FILE_MB, _MAX_FILE_MB = 1, 10240

# AppSetting keys tracking the outcome of the last run (surfaced read-only in
# the Settings UI so the user can confirm backups are actually happening).
_LAST_RUN_KEY = "backup_last_run_at"
_LAST_STATUS_KEY = "backup_last_status"
_LAST_ERROR_KEY = "backup_last_error"
_LAST_DETAIL_KEY = "backup_last_detail"

# One run at a time: two in the same second would write the same archive names.
_RUN_LOCK = LoopLock()


@dataclass(frozen=True)
class BackupConfig:
    enabled: bool
    dir: str
    retention: int
    canvases: bool = DEFAULT_CANVASES
    local_workspaces: bool = DEFAULT_LOCAL_WORKSPACES
    max_file_mb: int = DEFAULT_MAX_FILE_MB


@dataclass(frozen=True)
class BackupResult:
    ok: bool
    # "ok" | "skipped" | "error" — "skipped" means the run couldn't proceed
    # (disabled, no dir, non-sqlite DB) rather than failing outright.
    status: str
    detail: str
    db_snapshot: str | None = None
    blobs_copied: int = 0
    # Total blob files present in the destination mirror after the run (a
    # superset of ``blobs_copied`` — it counts everything already there too).
    blobs_total: int = 0
    definitions_archive: str | None = None
    canvas_archive: str | None = None
    workspace_archives: list[str] = field(default_factory=list)


async def resolve_backup_enabled(session: AsyncSession) -> bool:
    db_value = await _get_db_value(session, "backup_enabled")
    if isinstance(db_value, bool):
        return db_value
    return DEFAULT_ENABLED


async def resolve_backup_dir(session: AsyncSession) -> str:
    db_value = await _get_db_value(session, "backup_dir")
    if isinstance(db_value, str) and db_value.strip():
        return db_value.strip()
    return DEFAULT_DIR


async def resolve_backup_retention(session: AsyncSession) -> int:
    db_value = await _get_db_value(session, "backup_retention")
    if isinstance(db_value, bool) or not isinstance(db_value, (int, float)):
        value = DEFAULT_RETENTION
    else:
        value = int(db_value)
    return max(_MIN_RETENTION, min(value, _MAX_RETENTION))


async def resolve_backup_canvases(session: AsyncSession) -> bool:
    db_value = await _get_db_value(session, "backup_canvases")
    return db_value if isinstance(db_value, bool) else DEFAULT_CANVASES


async def resolve_backup_local_workspaces(session: AsyncSession) -> bool:
    db_value = await _get_db_value(session, "backup_local_workspaces")
    return db_value if isinstance(db_value, bool) else DEFAULT_LOCAL_WORKSPACES


async def resolve_backup_max_file_mb(session: AsyncSession) -> int:
    db_value = await _get_db_value(session, "backup_max_file_mb")
    if isinstance(db_value, bool) or not isinstance(db_value, (int, float)):
        return DEFAULT_MAX_FILE_MB
    return max(_MIN_FILE_MB, min(int(db_value), _MAX_FILE_MB))


async def resolve_backup_config(session: AsyncSession) -> BackupConfig:
    return BackupConfig(
        enabled=await resolve_backup_enabled(session),
        dir=await resolve_backup_dir(session),
        retention=await resolve_backup_retention(session),
        canvases=await resolve_backup_canvases(session),
        local_workspaces=await resolve_backup_local_workspaces(session),
        max_file_mb=await resolve_backup_max_file_mb(session),
    )


async def resolve_backup_status(session: AsyncSession) -> dict[str, Any]:
    """Effective backup settings + last-run state for the Settings UI."""
    cfg = await resolve_backup_config(session)
    return {
        "backup_enabled": cfg.enabled,
        "backup_dir": cfg.dir,
        "backup_retention": cfg.retention,
        "backup_canvases": cfg.canvases,
        "backup_local_workspaces": cfg.local_workspaces,
        "backup_max_file_mb": cfg.max_file_mb,
        "backup_last_run_at": await _get_db_value(session, _LAST_RUN_KEY),
        "backup_last_status": await _get_db_value(session, _LAST_STATUS_KEY),
        "backup_last_error": await _get_db_value(session, _LAST_ERROR_KEY),
        "backup_last_detail": await _get_db_value(session, _LAST_DETAIL_KEY),
    }


def _sqlite_file_path(database_url: str) -> Path | None:
    """Return the on-disk path for a SQLite URL, or ``None`` for other engines.

    Handles the ``sqlite`` / ``sqlite+aiosqlite`` driver forms. An in-memory
    database (``:memory:``) has no file to snapshot, so it maps to ``None`` too.
    """
    from sqlalchemy.engine import make_url

    url = make_url(database_url)
    if not url.get_backend_name().startswith("sqlite"):
        return None
    if not url.database or url.database == ":memory:":
        return None
    return Path(url.database)


def _vacuum_into(src: Path, dest: Path) -> None:
    """Write a consistent snapshot of the ``src`` SQLite file to ``dest``.

    ``VACUUM INTO`` reads a committed, point-in-time image of the database — WAL
    included — so it is safe to call against the live app's database file from a
    separate connection without blocking writers or risking a torn copy.
    """
    conn = sqlite3.connect(str(src))
    try:
        # SQLite rejects VACUUM INTO onto an existing file; the timestamped name
        # makes a collision unlikely, but guard anyway (e.g. two manual runs in
        # the same second).
        dest.unlink(missing_ok=True)
        conn.execute("VACUUM INTO ?", (str(dest),))
    finally:
        conn.close()


def _mirror_blobs(src_root: Path, dest_root: Path) -> tuple[int, int]:
    """Copy blob files missing from the destination mirror.

    Returns ``(copied, total)`` where ``copied`` is the number of files newly
    written this run and ``total`` is the number of blob files present in the
    destination mirror afterwards (a superset of ``copied`` — an unchanged run
    copies 0 but ``total`` still reflects everything already mirrored). Content
    addressing means a given relative path always holds the same bytes, so an
    existing destination file is never stale — we skip it. ``.tmp`` files are
    in-flight writes from the live store and are ignored.
    """
    copied = 0
    if src_root.exists():
        for path in src_root.rglob("*"):
            if not path.is_file() or path.name.endswith(".tmp"):
                continue
            rel = path.relative_to(src_root)
            dest = dest_root / rel
            if dest.exists():
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, dest)
            copied += 1
    total = _count_blobs(dest_root)
    return copied, total


def _count_blobs(root: Path) -> int:
    """Count blob files under ``root`` (ignoring in-flight ``.tmp`` writes)."""
    if not root.exists():
        return 0
    return sum(1 for p in root.rglob("*") if p.is_file() and not p.name.endswith(".tmp"))


def _prune_snapshots(db_dir: Path, retention: int) -> None:
    """Keep the newest ``retention`` dated DB snapshots, delete the rest."""
    snapshots = sorted(
        (p for p in db_dir.glob("precursor-*.db") if p.is_file()),
        key=lambda p: p.name,
        reverse=True,
    )
    for stale in snapshots[retention:]:
        try:
            stale.unlink()
        except OSError:  # pragma: no cover - defensive
            logger.warning("Failed to prune old backup snapshot %s", stale, exc_info=True)


@dataclass(frozen=True)
class FolderJob:
    """One folder to zip: ``<dest>/<subdir>/<prefix>-<stamp>.zip``."""

    label: str
    src: Path
    subdir: str
    prefix: str


def _run_folder_job(
    job: FolderJob, dest_dir: Path, stamp: str, retention: int, max_file_bytes: int
) -> tuple[str | None, str]:
    """Archive one folder; returns (archive path, detail sentence).

    A folder that is gone or fails is reported, never fatal: one bad workspace
    must not stop the other archives or the DB snapshot's success.
    """
    if not job.src.is_dir():
        return None, f"{job.label} skipped: folder not found."
    src, dest = job.src.resolve(), dest_dir.resolve()
    if src == dest or dest in src.parents:
        # Its archives and open .tmp would be zipped into themselves.
        return None, f"{job.label} skipped: it is the backup folder or inside it."
    out = dest_dir / job.subdir
    try:
        out.mkdir(parents=True, exist_ok=True)
        archive = out / f"{job.prefix}-{stamp}.zip"
        stats = backup_archive.archive_folder(
            job.src, archive, max_file_bytes=max_file_bytes, honour_gitignore=True, exclude=dest_dir
        )
        backup_archive.prune_archives(out, job.prefix, retention)
    except Exception as exc:
        logger.exception("Backup of %s failed", job.label)
        return None, f"{job.label} failed: {exc}."
    return str(archive), backup_archive.describe(job.label, stats)


def _run_backup_sync(
    db_file: Path | None,
    blobs_dir: Path,
    dest_dir: Path,
    retention: int,
    definitions_dir: Path | None = None,
    canvas_job: FolderJob | None = None,
    workspace_jobs: Sequence[FolderJob] = (),
    max_file_mb: int = DEFAULT_MAX_FILE_MB,
) -> BackupResult:
    """Blocking backup body — executed off the event loop via ``to_thread``."""
    dest_dir.mkdir(parents=True, exist_ok=True)

    db_snapshot: str | None = None
    if db_file is not None and db_file.exists():
        snap_dir = dest_dir / "db"
        snap_dir.mkdir(parents=True, exist_ok=True)
        stamp = utcnow().strftime("%Y%m%d-%H%M%S")
        snapshot = snap_dir / f"precursor-{stamp}.db"
        _vacuum_into(db_file, snapshot)
        _prune_snapshots(snap_dir, retention)
        db_snapshot = str(snapshot)

    copied, total = _mirror_blobs(blobs_dir, dest_dir / "blobs")

    stamp = utcnow().strftime("%Y%m%d-%H%M%S")
    definitions_archive: str | None = None
    definitions_files = 0
    if definitions_dir is not None and definitions_dir.is_dir():
        defs_out = dest_dir / "definitions"
        defs_out.mkdir(parents=True, exist_ok=True)
        archive = defs_out / f"definitions-{stamp}.zip"
        definitions_files = backup_archive.archive_folder(definitions_dir, archive).files
        backup_archive.prune_archives(defs_out, "definitions", retention)
        definitions_archive = str(archive)

    blobs_summary = f"blobs: {total} mirrored ({copied} new)"
    if db_snapshot is None:
        detail = f"{blobs_summary.capitalize()}. No SQLite DB file to snapshot."
    else:
        detail = f"DB snapshot written; {blobs_summary}."
    if definitions_archive is not None:
        detail += f" Definitions archived ({definitions_files} files)."

    max_file_bytes = max_file_mb * 1024 * 1024
    canvas_archive: str | None = None
    if canvas_job is not None:
        canvas_archive, sentence = _run_folder_job(
            canvas_job, dest_dir, stamp, retention, max_file_bytes
        )
        detail += " " + sentence
    workspace_archives: list[str] = []
    for job in workspace_jobs:
        archive_path, sentence = _run_folder_job(job, dest_dir, stamp, retention, max_file_bytes)
        if archive_path is not None:
            workspace_archives.append(archive_path)
        detail += " " + sentence
    return BackupResult(
        ok=True,
        status="ok",
        detail=detail,
        db_snapshot=db_snapshot,
        blobs_copied=copied,
        blobs_total=total,
        definitions_archive=definitions_archive,
        canvas_archive=canvas_archive,
        workspace_archives=workspace_archives,
    )


def _covered_by_definitions(root: Path) -> bool:
    """Whether the definitions archive already holds all of this workspace's files.

    True for the definitions folder itself, or a folder inside it. A workspace
    that only contains the definitions folder holds other files too, so it is
    backed up (the definitions are then in both archives).
    """
    defs = Path(get_settings().definitions_dir).resolve()
    here = root.resolve()
    return here == defs or defs in here.parents


async def _folder_jobs(
    session: AsyncSession, cfg: BackupConfig
) -> tuple[FolderJob | None, list[FolderJob]]:
    """The canvas and local-workspace folders this run should zip.

    Git workspaces are left out (their remote is the backup), as are the
    built-in canvas workspace (zipped on its own) and the workspace holding the
    definitions (zipped by the definitions archive). An attached folder is
    Precursor's to read only when the user ticked it.
    """
    canvas_job = None
    if cfg.canvases:
        canvas_job = FolderJob("Canvases", canvas_root(), "canvas", "canvas")
    jobs: list[FolderJob] = []
    if cfg.local_workspaces:
        rows = (
            await session.execute(
                select(Workspace).where(Workspace.kind == "local").order_by(Workspace.slug)
            )
        ).scalars()
        for ws in rows:
            root = workspace_root(ws)
            if ws.slug == CANVAS_WORKSPACE_SLUG or _covered_by_definitions(root):
                continue
            if ws.path and not ws.backup_enabled:
                continue
            jobs.append(
                FolderJob(
                    f"Workspace {ws.name}", root, f"workspaces/{ws.slug}", f"workspace-{ws.slug}"
                )
            )
    return canvas_job, jobs


async def _record_state(status: str, error: str | None, detail: str | None = None) -> None:
    """Persist last-run state so the UI can show whether backups succeed."""
    from precursor.backend.models import AppSetting

    now = utcnow().isoformat()
    payload = {
        _LAST_RUN_KEY: now,
        _LAST_STATUS_KEY: status,
        _LAST_ERROR_KEY: error,
        _LAST_DETAIL_KEY: detail,
    }
    import json

    async with SessionLocal() as session:
        for key, value in payload.items():
            row = await session.get(AppSetting, key)
            encoded = json.dumps(value)
            if row is None:
                session.add(AppSetting(key=key, value=encoded))
            else:
                row.value = encoded
        await session.commit()


async def run_backup(*, record: bool = True) -> BackupResult:
    """Run one backup, never two at once (the ticker and "Back up now" can overlap)."""
    async with _RUN_LOCK:
        return await _run_backup(record=record)


async def _run_backup(*, record: bool) -> BackupResult:
    """Run one backup using the current DB-stored settings.

    Returns a :class:`BackupResult`; a ``skipped`` status means the run was a
    no-op (disabled or misconfigured) rather than a failure. When ``record`` is
    true the outcome is written to the last-run AppSetting keys for the UI.
    """
    async with SessionLocal() as session:
        cfg = await resolve_backup_config(session)
        canvas_job, workspace_jobs = (
            await _folder_jobs(session, cfg) if cfg.enabled and cfg.dir else (None, [])
        )

    if not cfg.enabled:
        return BackupResult(ok=False, status="skipped", detail="Backup is disabled.")
    if not cfg.dir:
        return BackupResult(ok=False, status="skipped", detail="No backup folder configured.")

    dest_dir = local_folder(cfg.dir)
    if dest_dir is None:
        # Never resolved against this drive: it would back up into a folder nobody chose.
        error = (
            f"The backup folder {cfg.dir} is not a folder of this machine (a path of another"
            " system, or not absolute); choose one in Settings → Backup."
        )
        if record:
            await _record_state("error", error)
        return BackupResult(ok=False, status="error", detail=error)

    settings = get_settings()
    db_file = _sqlite_file_path(settings.database_url)
    blobs_dir = Path(settings.blobs_dir)

    try:
        result = await asyncio.to_thread(
            _run_backup_sync,
            db_file,
            blobs_dir,
            dest_dir,
            cfg.retention,
            Path(settings.definitions_dir),
            canvas_job,
            workspace_jobs,
            cfg.max_file_mb,
        )
    except Exception as exc:
        logger.exception("Backup run failed")
        if record:
            await _record_state("error", str(exc))
        return BackupResult(ok=False, status="error", detail=str(exc))

    if record:
        await _record_state("ok", None, result.detail)
    logger.info("Backup complete: %s", result.detail)
    return result


async def backup_due(session: AsyncSession, interval_seconds: int) -> bool:
    """True when enabled and no successful backup ran within ``interval_seconds``."""
    if not await resolve_backup_enabled(session):
        return False
    if not await resolve_backup_dir(session):
        return False
    last_run = await _get_db_value(session, _LAST_RUN_KEY)
    last_status = await _get_db_value(session, _LAST_STATUS_KEY)
    if not isinstance(last_run, str) or last_status != "ok":
        return True
    try:
        last = datetime.fromisoformat(last_run)
    except ValueError:
        return True
    if last.tzinfo is None:
        last = last.replace(tzinfo=UTC)
    elapsed = (utcnow() - last).total_seconds()
    return elapsed >= interval_seconds

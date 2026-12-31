"""Restore a folder backup (``services/backup.py``) into an instance's data directory.

Two steps, so ``--dry-run`` and the real run share the checks: :func:`build_plan`
reads the backup and refuses anything unsafe without writing a byte, and
:func:`apply` carries the plan out. Everything that can be refused is refused in
the plan, so a refusal never leaves a half-restored instance.

What a restore does *not* do: delete. Blobs and archive contents are merged into
what is there (same-named files are overwritten, unknown files are kept), and
the current database and archived folders are copied to
``<data_dir>/restore-backups/<stamp>/`` first. The database is the last thing
swapped, by rename, so an interrupted run leaves the old one in place and a
re-run finishes the job (the merges are idempotent).
"""

from __future__ import annotations

import contextlib
import re
import shutil
import sqlite3
import stat
import zipfile
import zlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from precursor.backend import instances, supervisor
from precursor.backend.clock import utcnow
from precursor.backend.config import CANVAS_WORKSPACE_SLUG, Settings
from precursor.backend.services.backup import _sqlite_file_path, _vacuum_into
from precursor.backend.services.backup_archive import archive_folder
from precursor.backend.services.workspace_paths import local_folder

SAFETY_DIR = "restore-backups"
_STAMP = re.compile(r"(\d{8}-\d{6})")
_SNAPSHOT = re.compile(r"^precursor-(\d{8}-\d{6})\.db$")


class RestoreError(RuntimeError):
    """The backup can't be restored (or not into this instance)."""


@dataclass(frozen=True)
class ArchiveKind:
    """A folder the backup zips: ``<backup>/<subdir>/<prefix>-<stamp>.zip``."""

    name: str
    subdir: str
    dest: Path


@dataclass(frozen=True)
class ArchivePlan:
    kind: ArchiveKind
    archive: Path
    files: list[str]
    new: int
    overwritten: int


@dataclass(frozen=True)
class Plan:
    data_dir: Path
    db_file: Path
    snapshot: Path
    revision: str
    blobs_src: Path
    blobs_dest: Path
    blobs_new: int
    archives: list[ArchivePlan]
    absent: list[str]
    warnings: list[str] = field(default_factory=list)


def _kinds(cfg: Settings) -> list[ArchiveKind]:
    # One row per zipped folder; the workspace archives of #616 join here.
    return [
        ArchiveKind("definitions", "definitions", Path(cfg.definitions_dir)),
        ArchiveKind("canvas", "canvas", Path(cfg.workspaces_dir) / CANVAS_WORKSPACE_SLUG),
    ]


def _stamp(path: Path) -> str | None:
    found = _STAMP.search(path.name)
    return found.group(1) if found else None


def find_snapshot(backup_dir: Path, choice: str) -> Path:
    """The snapshot named by ``choice``: ``latest``, a file name, a stamp or a path."""
    db_dir = backup_dir / "db"
    snapshots = sorted(p for p in db_dir.glob("precursor-*.db") if p.is_file())
    if not snapshots:
        raise RestoreError(f"No database snapshot under {db_dir}. Is this a Precursor backup?")
    if choice == "latest":
        return snapshots[-1]
    wanted = {choice, f"precursor-{choice}.db", f"precursor-{choice}"}
    for path in snapshots:
        if path.name in wanted:
            return path
    names = ", ".join(p.name for p in snapshots[-5:])
    raise RestoreError(f"No snapshot {choice!r} in {db_dir}. Newest: {names}")


def _matching_archive(directory: Path, kind: ArchiveKind, stamp: str | None) -> Path | None:
    """The archive written by the run of ``stamp``: the first at or after it.

    A run snapshots the database first and zips the folders seconds later, so
    the archive's stamp is the snapshot's or a little after. Older retention
    pairs fall back to the newest archive before it.
    """
    archives = sorted(directory.glob(f"{kind.name}-*.zip"))
    archives = [a for a in archives if a.is_file()]
    if not archives:
        return None
    if stamp is not None:
        for archive in archives:
            if (_stamp(archive) or "") >= stamp:
                return archive
    return archives[-1]


def _read_snapshot(snapshot: Path) -> tuple[str, list[str]]:
    """The snapshot's Alembic revision and the machine-specific settings to warn about.

    Opened read-only. Refuses a file that isn't a healthy SQLite database or that
    a newer Precursor migrated.
    """
    from precursor.backend import db

    try:
        with contextlib.closing(
            sqlite3.connect(f"{snapshot.resolve().as_uri()}?mode=ro", uri=True)
        ) as con:
            if con.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise RestoreError(f"{snapshot.name} failed SQLite's integrity check.")
            try:
                row = con.execute("SELECT version_num FROM alembic_version").fetchone()
            except sqlite3.OperationalError:
                row = None
            if row is None:
                raise RestoreError(f"{snapshot.name} has no schema revision: not a Precursor DB.")
            revision = str(row[0])
            if revision not in db._known_revisions() and revision not in db._SQUASHED_REVISIONS:
                raise RestoreError(
                    f"{snapshot.name} is at schema revision {revision!r}, which this "
                    "Precursor does not know: it was written by a newer build. Update "
                    "Precursor (`precursor service update`) and restore again."
                )
            return revision, _machine_warnings(con)
    except sqlite3.DatabaseError as exc:
        raise RestoreError(f"{snapshot.name} is not a readable SQLite database ({exc}).") from exc


def _machine_warnings(con: sqlite3.Connection) -> list[str]:
    """Settings that name a path of the machine that made the backup."""
    out: list[str] = []
    try:
        row = con.execute("SELECT value FROM app_settings WHERE key = 'backup_dir'").fetchone()
        folder = (row[0] or "").strip().strip('"') if row else ""
        if folder and (shown := _not_here(folder, None)):
            out.append(f"The backup folder setting points at {shown}.")
        for name, path, subdir in con.execute(
            "SELECT name, path, subdir FROM workspaces WHERE path IS NOT NULL AND path != ''"
        ):
            if shown := _not_here(path, subdir):
                out.append(
                    f"Workspace {name!r} is attached to {shown};"
                    " point it at its folder here with Change folder… in Files."
                )
    except sqlite3.DatabaseError:
        pass
    return out


def _not_here(raw: str, subdir: str | None) -> str | None:
    """``raw`` (+ ``subdir``) and why it isn't a folder of this machine; None when it is."""
    root = local_folder(raw)
    if root is None:
        # Shown as stored: on Windows, a Mac's path would print as drive-relative.
        return f"{raw}, a path of another system"
    # The attached folder itself: inside a repository, its root + subdir.
    folder = root / (subdir or "").strip("/")
    return None if folder.exists() else f"{folder}, missing on this machine"


def _check_target(dest: Path, name: str, archive: Path) -> None:
    """Refuse an entry that can't be written where it says (before any write)."""
    target = dest / name
    reason = None
    if target.is_dir():
        reason = "a folder is already there"
    elif any(p.is_file() for p in target.parents if p != dest and dest in p.parents):
        reason = "a file is in the way of its folder"
    elif not target.resolve().is_relative_to(dest.resolve()):
        reason = "it would leave the folder"
    if reason:
        raise RestoreError(f"Cannot extract {name!r} from {archive.name}: {reason}.")


def _check_name(info: zipfile.ZipInfo, archive: Path) -> None:
    """Refuse names that are absolute, climb out, hold a drive, stream or backslash."""
    name = info.filename
    pure = PurePosixPath(name)
    if (
        "\\" in name
        or pure.is_absolute()
        or ".." in pure.parts
        or not pure.parts
        or any(":" in part for part in pure.parts)
        or stat.S_ISLNK(info.external_attr >> 16)
    ):
        raise RestoreError(f"{archive.name} holds an unsafe entry {name!r}.")


def _check_layout(names: list[str], archive: Path) -> None:
    """Refuse two entries for one path, or a file that is another entry's folder."""
    files: set[str] = set()
    folders: set[str] = set()
    for name in names:
        pure = PurePosixPath(name)
        key = pure.as_posix().casefold()
        parents = {p.as_posix().casefold() for p in pure.parents if p.parts}
        if key in files or key in folders or parents & files:
            raise RestoreError(f"{archive.name} holds conflicting entries for {name!r}.")
        files.add(key)
        folders |= parents


def _verify_members(zf: zipfile.ZipFile, names: list[str]) -> None:
    """Read every member through (checking its CRC) before anything is written."""
    for name in names:
        with zf.open(name) as member:
            while member.read(1 << 20):
                pass


def _safe_files(archive: Path, dest: Path) -> list[str]:
    """The archive's file names, refusing an archive that can't be extracted safely."""
    names: list[str] = []
    try:
        with zipfile.ZipFile(archive) as zf:
            for info in zf.infolist():
                if info.is_dir():
                    continue
                _check_name(info, archive)
                _check_target(dest, info.filename, archive)
                names.append(info.filename)
            _check_layout(names, archive)
            _verify_members(zf, names)
    except (zipfile.BadZipFile, OSError, zlib.error) as exc:
        raise RestoreError(f"{archive.name} is not a valid zip ({exc}).") from exc
    return names


def _plan_archives(
    backup_dir: Path, cfg: Settings, stamp: str | None
) -> tuple[list[ArchivePlan], list[str], list[str]]:
    plans: list[ArchivePlan] = []
    absent: list[str] = []
    warnings: list[str] = []
    for kind in _kinds(cfg):
        archive = _matching_archive(backup_dir / kind.subdir, kind, stamp)
        if archive is None:
            absent.append(kind.name)
            continue
        if not _same_run(stamp, _stamp(archive)):
            warnings.append(
                f"{archive.name} was not written in the same run as the snapshot "
                f"(its own archive is gone): {kind.name} may be newer or older than the database."
            )
        files = _safe_files(archive, kind.dest)
        overwritten = sum(1 for f in files if (kind.dest / f).exists())
        plans.append(ArchivePlan(kind, archive, files, len(files) - overwritten, overwritten))
    return plans, absent, warnings


def _parse_stamp(stamp: str) -> datetime:
    return datetime.strptime(stamp, "%Y%m%d-%H%M%S").replace(tzinfo=UTC)


def _same_run(snapshot: str | None, archive: str | None) -> bool:
    """Whether two stamps are close enough (5 minutes) to come from one backup run."""
    if snapshot is None or archive is None:
        return True
    gap = _parse_stamp(archive) - _parse_stamp(snapshot)
    return abs(gap.total_seconds()) <= 300


def _missing_blobs(src: Path, dest: Path) -> list[Path]:
    if not src.is_dir():
        return []
    return [
        p
        for p in src.rglob("*")
        if p.is_file()
        and not p.name.endswith(".tmp")
        and not _same_size(p, dest / p.relative_to(src))
    ]


def _same_size(src: Path, dest: Path) -> bool:
    """Whether ``dest`` already holds ``src``: blobs are content-addressed, so a
    different size is a truncated copy from an interrupted run."""
    return dest.is_file() and dest.stat().st_size == src.stat().st_size


def build_plan(backup_dir: Path, cfg: Settings, snapshot: str = "latest") -> Plan:
    """Read ``backup_dir`` and decide what a restore into ``cfg``'s instance would do."""
    backup_dir = backup_dir.resolve()
    if not backup_dir.is_dir():
        raise RestoreError(f"{backup_dir} is not a folder.")
    db_file = _sqlite_file_path(cfg.database_url)
    if db_file is None:
        raise RestoreError("This instance does not use a SQLite database file; cannot restore.")
    chosen = find_snapshot(backup_dir, snapshot)
    revision, warnings = _read_snapshot(chosen)
    found = _SNAPSHOT.match(chosen.name)
    archives, absent, pairing = _plan_archives(backup_dir, cfg, found.group(1) if found else None)
    blobs_src, blobs_dest = backup_dir / "blobs", Path(cfg.blobs_dir)
    return Plan(
        data_dir=Path(cfg.data_dir).resolve(),
        db_file=db_file,
        snapshot=chosen,
        revision=revision,
        blobs_src=blobs_src,
        blobs_dest=blobs_dest,
        blobs_new=len(_missing_blobs(blobs_src, blobs_dest)),
        archives=archives,
        absent=absent,
        warnings=[*warnings, *pairing],
    )


def describe(plan: Plan) -> list[str]:
    """The plan as lines for a person (what a dry run prints)."""
    lines = [
        f"Database: {plan.snapshot.name} (schema {plan.revision}) replaces {plan.db_file}",
        f"Blobs: {plan.blobs_new} new file(s) added to {plan.blobs_dest}; none deleted",
    ]
    for item in plan.archives:
        lines.append(
            f"{item.kind.name.capitalize()}: {item.archive.name} into {item.kind.dest}: "
            f"{item.new} new, {item.overwritten} overwritten; none deleted"
        )
    lines += [f"{name.capitalize()}: no archive in this backup, left as is" for name in plan.absent]
    lines += [f"Warning: {w}" for w in plan.warnings]
    return lines


def ensure_stopped(cfg: Settings, *, stop: bool) -> None:
    """Refuse while the instance runs, or stop it when ``stop`` is set."""
    state = supervisor.status(cfg)
    if not state.running:
        return
    which = f"--instance {cfg.instance} " if cfg.instance not in ("", "default") else ""
    if not stop:
        raise RestoreError(
            f"Precursor is running. Stop it first (`precursor {which}service stop`) "
            "or pass --stop; it is not started again afterwards."
        )
    try:
        supervisor.stop(cfg=cfg)
    except supervisor.SupervisorError as exc:
        raise RestoreError(f"Could not stop Precursor: {exc}") from exc


def _safety_copy(plan: Plan) -> Path:
    base = plan.data_dir / SAFETY_DIR
    base.mkdir(parents=True, exist_ok=True)
    stamp = utcnow().strftime("%Y%m%d-%H%M%S")
    for attempt in range(1000):
        target = base / (stamp if attempt == 0 else f"{stamp}-{attempt}")
        try:
            target.mkdir()
        except FileExistsError:
            continue  # never reuse (and overwrite) an earlier recovery copy
        break
    else:  # pragma: no cover - a thousand restores in one second
        raise RestoreError(f"No free safety copy folder under {base}.")
    if plan.db_file.exists():
        _copy_current_db(plan.db_file, target)
    for item in plan.archives:
        if item.kind.dest.is_dir():
            stats = archive_folder(item.kind.dest, target / f"{item.kind.name}.zip")
            if stats.unreadable:
                # archive_folder skips what it can't read; extracting over those
                # files would destroy contents the safety copy never held.
                shown = ", ".join(stats.unreadable[:3])
                more = f" and {len(stats.unreadable) - 3} more" if len(stats.unreadable) > 3 else ""
                raise RestoreError(
                    f"Could not read {shown}{more} in {item.kind.dest} for the safety copy "
                    f"(partial copy in {target}); nothing was restored."
                )
    return target


def _copy_current_db(db_file: Path, target: Path) -> None:
    """A consistent copy of the current database, or a raw one when it is too damaged."""
    try:
        _vacuum_into(db_file, target / db_file.name)
    except sqlite3.DatabaseError:
        # The usual reason to restore: copy the files as they are, WAL included.
        for suffix in ("", "-wal", "-shm"):
            source = Path(str(db_file) + suffix)
            if source.exists():
                shutil.copy2(source, target / source.name)


def _merge_blobs(plan: Plan) -> None:
    for path in _missing_blobs(plan.blobs_src, plan.blobs_dest):
        dest = plan.blobs_dest / path.relative_to(plan.blobs_src)
        dest.parent.mkdir(parents=True, exist_ok=True)
        # Staged and renamed: an interrupted copy never leaves a truncated blob in place.
        staged = dest.with_name(dest.name + ".tmp")
        try:
            shutil.copy2(path, staged)
            staged.replace(dest)
        finally:
            staged.unlink(missing_ok=True)


def _extract(item: ArchivePlan) -> None:
    item.kind.dest.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(item.archive) as zf:
        for name in item.files:
            target = item.kind.dest / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with zf.open(name) as src, target.open("wb") as out:
                shutil.copyfileobj(src, out)


def _swap_database(plan: Plan) -> None:
    """Replace the database by rename, after removing the old one's WAL and SHM.

    A stale ``-wal`` next to a different main file is replayed into it by
    SQLite, corrupting it: they go before the new file arrives.
    """
    plan.db_file.parent.mkdir(parents=True, exist_ok=True)
    staged = plan.db_file.with_name(plan.db_file.name + ".restore.tmp")
    try:
        shutil.copy2(plan.snapshot, staged)
        for suffix in ("-wal", "-shm"):
            Path(str(plan.db_file) + suffix).unlink(missing_ok=True)
        staged.replace(plan.db_file)
    except OSError as exc:
        raise RestoreError(f"Could not replace {plan.db_file}: {exc}") from exc
    finally:
        staged.unlink(missing_ok=True)


def _carry_out(plan: Plan) -> None:
    _merge_blobs(plan)
    for item in plan.archives:
        _extract(item)
    _swap_database(plan)


def apply(plan: Plan, *, safety_copy: bool = True) -> list[str]:
    """Carry out ``plan`` while holding the data directory; returns lines to print."""
    lines: list[str] = []
    saved: Path | None = None
    try:
        with instances.exclusive_data_dir(str(plan.data_dir)):
            if safety_copy:
                saved = _safety_copy(plan)
                lines.append(f"Safety copy of the current data: {saved}")
            _carry_out(plan)
    except instances.DataDirInUseError as exc:
        raise RestoreError(f"{exc} Stop it first, or pass --stop.") from exc
    except (RestoreError, OSError, zipfile.BadZipFile) as exc:
        where = f" The current data is saved in {saved}." if saved else ""
        if isinstance(exc, RestoreError):
            raise RestoreError(f"{exc}{where}") from exc
        raise RestoreError(
            f"Restore interrupted: {exc}. The database is replaced last, so it is unchanged "
            f"if it was not reached; run the command again to finish.{where}"
        ) from exc
    return [*lines, *describe(plan), "Restored. Start Precursor again when you are ready."]

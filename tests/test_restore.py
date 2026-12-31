"""Tests for ``precursor restore``: plan, refusals, merge-not-delete, dry run, CLI.

Every test works in ``tmp_path``; the backup is written by the real
``backup._run_backup_sync`` so a change to its layout fails here.
"""

from __future__ import annotations

import sqlite3
import zipfile
from pathlib import Path

import pytest

from precursor.backend import instances, restore_cli, supervisor
from precursor.backend.config import Settings
from precursor.backend.db import _known_revisions
from precursor.backend.services import backup as backup_svc
from precursor.backend.services import backup_archive, restore


def _make_db(path: Path, *, revision: str | None = None, marker: str = "x") -> None:
    rev = revision or sorted(_known_revisions())[0]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.unlink(missing_ok=True)
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE alembic_version (version_num TEXT)")
    con.execute("INSERT INTO alembic_version VALUES (?)", (rev,))
    con.execute("CREATE TABLE app_settings (key TEXT, value TEXT)")
    con.execute("CREATE TABLE workspaces (name TEXT, path TEXT, subdir TEXT)")
    con.execute("CREATE TABLE marker (v TEXT)")
    con.execute("INSERT INTO marker VALUES (?)", (marker,))
    con.commit()
    con.close()


def _cfg(data: Path) -> Settings:
    return Settings(
        _env_file=None,
        data_dir=str(data),
        database_url=f"sqlite+aiosqlite:///{(data / 'precursor.db').as_posix()}",
    )


def _marker(db: Path) -> str:
    con = sqlite3.connect(db)
    try:
        return str(con.execute("SELECT v FROM marker").fetchone()[0])
    finally:
        con.close()


@pytest.fixture
def source(tmp_path: Path) -> tuple[Path, Path]:
    """(backup_dir, source_cfg_data_dir) written by a real backup run."""
    src = tmp_path / "src"
    cfg = _cfg(src)
    _make_db(src / "precursor.db", marker="from-backup")
    (src / "blobs" / "ab" / "cd").mkdir(parents=True)
    (src / "blobs" / "ab" / "cd" / "abcd1").write_bytes(b"blob1")
    defs = Path(cfg.definitions_dir)
    defs.mkdir(parents=True)
    (defs / "a.md").write_text("from backup")
    backup = tmp_path / "backup"
    backup_svc._run_backup_sync(src / "precursor.db", Path(cfg.blobs_dir), backup, 7, defs)
    return backup, src


def _target(tmp_path: Path) -> tuple[Settings, Path]:
    dst = tmp_path / "dst"
    _make_db(dst / "precursor.db", marker="current")
    (dst / "precursor.db-wal").write_bytes(b"stale")
    (dst / "precursor.db-shm").write_bytes(b"stale")
    cfg = _cfg(dst)
    Path(cfg.blobs_dir, "zz").mkdir(parents=True)
    Path(cfg.blobs_dir, "zz", "unknown").write_bytes(b"keep")
    defs = Path(cfg.definitions_dir)
    defs.mkdir(parents=True)
    (defs / "a.md").write_text("current")
    (defs / "own.md").write_text("mine")
    return cfg, dst


def test_restore_merges_and_swaps(tmp_path: Path, source: tuple[Path, Path]) -> None:
    backup, _ = source
    cfg, dst = _target(tmp_path)
    plan = restore.build_plan(backup, cfg)
    lines = restore.apply(plan)
    assert _marker(dst / "precursor.db") == "from-backup"
    assert not (dst / "precursor.db-wal").exists()
    assert not (dst / "precursor.db-shm").exists()
    assert Path(cfg.blobs_dir, "ab", "cd", "abcd1").read_bytes() == b"blob1"
    assert Path(cfg.blobs_dir, "zz", "unknown").read_bytes() == b"keep"
    defs = Path(cfg.definitions_dir)
    assert (defs / "a.md").read_text() == "from backup"
    assert (defs / "own.md").read_text() == "mine"
    assert any("Safety copy" in line for line in lines)
    safety = next((dst / restore.SAFETY_DIR).iterdir())
    assert _marker(safety / "precursor.db") == "current"
    with zipfile.ZipFile(safety / "definitions.zip") as zf:
        assert zf.read("a.md") == b"current"


def test_snapshot_selection(tmp_path: Path, source: tuple[Path, Path]) -> None:
    backup, _ = source
    snap = next((backup / "db").glob("precursor-*.db"))
    older = backup / "db" / "precursor-20200101-000000.db"
    _make_db(older, marker="old")
    cfg, _ = _target(tmp_path)
    assert restore.find_snapshot(backup, "latest") == snap
    assert restore.find_snapshot(backup, "20200101-000000") == older
    assert restore.find_snapshot(backup, older.name) == older
    with pytest.raises(restore.RestoreError, match="No snapshot"):
        restore.find_snapshot(backup, "nope")
    plan = restore.build_plan(backup, cfg, "20200101-000000")
    assert plan.snapshot == older


def test_newer_revision_refused_before_any_write(tmp_path: Path, source: tuple[Path, Path]) -> None:
    backup, _ = source
    snap = next((backup / "db").glob("precursor-*.db"))
    _make_db(snap, revision="9999_from_the_future")
    cfg, dst = _target(tmp_path)
    with pytest.raises(restore.RestoreError, match="newer build"):
        restore.build_plan(backup, cfg)
    assert _marker(dst / "precursor.db") == "current"
    assert not (dst / restore.SAFETY_DIR).exists()


def test_not_a_database_refused(tmp_path: Path, source: tuple[Path, Path]) -> None:
    backup, _ = source
    next((backup / "db").glob("precursor-*.db")).write_bytes(b"not sqlite" * 50)
    cfg, _ = _target(tmp_path)
    with pytest.raises(restore.RestoreError):
        restore.build_plan(backup, cfg)


def test_zip_slip_refused(tmp_path: Path, source: tuple[Path, Path]) -> None:
    backup, _ = source
    archive = next((backup / "definitions").glob("definitions-*.zip"))
    with zipfile.ZipFile(archive, "a") as zf:
        zf.writestr("../escape.txt", "x")
    cfg, dst = _target(tmp_path)
    with pytest.raises(restore.RestoreError, match="unsafe"):
        restore.build_plan(backup, cfg)
    assert not (dst / "escape.txt").exists()
    assert _marker(dst / "precursor.db") == "current"


def test_canvas_archive_is_picked_up_when_present(
    tmp_path: Path, source: tuple[Path, Path]
) -> None:
    backup, _ = source
    canvas = tmp_path / "canvas-src"
    (canvas / "conv").mkdir(parents=True)
    (canvas / "conv" / "c.html").write_text("<p>hi</p>")
    out = backup / "canvas"
    out.mkdir()
    backup_archive.archive_folder(canvas, out / "canvas-29990101-000000.zip")
    cfg, _ = _target(tmp_path)
    plan = restore.build_plan(backup, cfg)
    assert {a.kind.name for a in plan.archives} == {"definitions", "canvas"}
    restore.apply(plan)
    assert (Path(cfg.workspaces_dir) / "canvas" / "conv" / "c.html").read_text() == "<p>hi</p>"


def test_absent_archives_are_reported(tmp_path: Path, source: tuple[Path, Path]) -> None:
    backup, _ = source
    cfg, _ = _target(tmp_path)
    plan = restore.build_plan(backup, cfg)
    assert plan.absent == ["canvas"]
    assert any("no archive" in line for line in restore.describe(plan))


def test_machine_specific_settings_warn(tmp_path: Path, source: tuple[Path, Path]) -> None:
    backup, _ = source
    snap = next((backup / "db").glob("precursor-*.db"))
    con = sqlite3.connect(snap)
    con.execute("INSERT INTO app_settings VALUES ('backup_dir', '\"/no/such/dir\"')")
    con.execute("INSERT INTO workspaces VALUES ('notes', '/no/such/folder', NULL)")
    # A folder inside a repository that is here, when the folder itself isn't.
    con.execute("INSERT INTO workspaces VALUES ('docs', ?, 'gone')", (str(tmp_path),))
    con.execute("INSERT INTO workspaces VALUES ('here', ?, NULL)", (str(tmp_path),))
    con.commit()
    con.close()
    cfg, _ = _target(tmp_path)
    warnings = restore.build_plan(backup, cfg).warnings
    assert len(warnings) == 3
    assert any("'docs'" in w and str(tmp_path / "gone") in w for w in warnings)


def test_running_instance_refused_or_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg, _ = _target(tmp_path)
    monkeypatch.setattr(restore.supervisor, "status", lambda c: supervisor.Status(True, None))
    stopped: list[Settings] = []
    monkeypatch.setattr(restore.supervisor, "stop", lambda cfg: stopped.append(cfg) or True)
    with pytest.raises(restore.RestoreError, match="running"):
        restore.ensure_stopped(cfg, stop=False)
    assert not stopped
    restore.ensure_stopped(cfg, stop=True)
    assert stopped == [cfg]


def test_data_dir_held_by_another_process_refused(
    tmp_path: Path, source: tuple[Path, Path]
) -> None:
    backup, _ = source
    cfg, dst = _target(tmp_path)
    plan = restore.build_plan(backup, cfg)
    from precursor.backend import file_lock

    with (
        file_lock.held(dst / "in-use.lock", blocking=False),
        pytest.raises(restore.RestoreError, match="Another Precursor"),
    ):
        restore.apply(plan)
    assert _marker(dst / "precursor.db") == "current"
    assert not (dst / restore.SAFETY_DIR).exists()
    assert not instances.data_dir_in_use(str(dst))


def test_dry_run_writes_nothing(
    tmp_path: Path,
    source: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    backup, _ = source
    cfg, dst = _target(tmp_path)
    before = sorted(p.relative_to(dst).as_posix() for p in dst.rglob("*"))
    monkeypatch.setattr(restore_cli, "get_settings", lambda: cfg)
    assert restore_cli.main([str(backup), "--dry-run"]) == 0
    assert "Dry run" in capsys.readouterr().out
    assert sorted(p.relative_to(dst).as_posix() for p in dst.rglob("*")) == before
    assert _marker(dst / "precursor.db") == "current"


def test_cli_restores_and_reports_errors(
    tmp_path: Path,
    source: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    backup, _ = source
    cfg, dst = _target(tmp_path)
    monkeypatch.setattr(restore_cli, "get_settings", lambda: cfg)
    assert restore_cli.main([str(backup), "--no-safety-copy"]) == 0
    assert _marker(dst / "precursor.db") == "from-backup"
    assert not (dst / restore.SAFETY_DIR).exists()
    assert restore_cli.main([str(tmp_path / "missing")]) == 1
    assert "not a folder" in capsys.readouterr().err


def test_corrupt_current_database_does_not_block_the_restore(
    tmp_path: Path, source: tuple[Path, Path]
) -> None:
    backup, _ = source
    cfg, dst = _target(tmp_path)
    (dst / "precursor.db").write_bytes(b"garbage" * 200)
    restore.apply(restore.build_plan(backup, cfg))
    assert _marker(dst / "precursor.db") == "from-backup"
    safety = next((dst / restore.SAFETY_DIR).iterdir())
    assert (safety / "precursor.db").read_bytes() == b"garbage" * 200


def test_extract_collisions_and_odd_names_refused_in_the_plan(
    tmp_path: Path, source: tuple[Path, Path]
) -> None:
    backup, _ = source
    archive = next((backup / "definitions").glob("definitions-*.zip"))
    cfg, dst = _target(tmp_path)
    defs = Path(cfg.definitions_dir)
    (defs / "adir").mkdir()
    for name, match in (("adir", "folder"), ("own.md/sub.md", "in the way"), ("d/x:y", "unsafe")):
        with zipfile.ZipFile(archive, "a") as zf:
            zf.writestr(name, "x")
        with pytest.raises(restore.RestoreError, match=match):
            restore.build_plan(backup, cfg)
        archive.unlink()
        backup_archive.archive_folder(Path(_cfg(tmp_path / "src").definitions_dir), archive)
    assert _marker(dst / "precursor.db") == "current"


def test_archive_from_another_run_warns(tmp_path: Path, source: tuple[Path, Path]) -> None:
    backup, _ = source
    older = backup / "db" / "precursor-20200101-000000.db"
    _make_db(older, marker="old")
    cfg, _ = _target(tmp_path)
    plan = restore.build_plan(backup, cfg, "20200101-000000")
    assert any("not written in the same run" in w for w in plan.warnings)
    assert not restore.build_plan(backup, cfg).warnings


def test_cli_stop_then_restore(
    tmp_path: Path, source: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    backup, _ = source
    cfg, dst = _target(tmp_path)
    monkeypatch.setattr(restore_cli, "get_settings", lambda: cfg)
    stopped: list[Settings] = []
    monkeypatch.setattr(restore.supervisor, "status", lambda c: supervisor.Status(True, None))
    monkeypatch.setattr(restore.supervisor, "stop", lambda cfg: stopped.append(cfg) or True)
    assert restore_cli.main([str(backup)]) == 1
    assert _marker(dst / "precursor.db") == "current"
    assert restore_cli.main([str(backup), "--stop"]) == 0
    assert stopped == [cfg]
    assert _marker(dst / "precursor.db") == "from-backup"


def _swap_archive(backup: Path, entries: dict[str, bytes], *, corrupt: bool = False) -> None:
    archive = next((backup / "definitions").glob("definitions-*.zip"))
    archive.unlink()
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_STORED) as zf:
        for name, data in entries.items():
            zf.writestr(name, data)
    if corrupt:
        raw = bytearray(archive.read_bytes())
        at = raw.index(b"payload-data")
        raw[at] ^= 0xFF
        archive.write_bytes(bytes(raw))


@pytest.mark.parametrize("name", ["..\\outside.txt", "C:\\x.txt", "\\\\host\\share\\x"])
def test_backslash_and_drive_entries_refused_even_without_a_destination(
    tmp_path: Path, source: tuple[Path, Path], name: str
) -> None:
    backup, _ = source
    _swap_archive(backup, {name: b"x"})
    cfg, _ = _target(tmp_path)
    import shutil

    shutil.rmtree(cfg.definitions_dir)
    with pytest.raises(restore.RestoreError, match="unsafe"):
        restore.build_plan(backup, cfg)


def test_corrupt_member_refused_before_any_write(tmp_path: Path, source: tuple[Path, Path]) -> None:
    backup, _ = source
    _swap_archive(backup, {"a.md": b"payload-data"}, corrupt=True)
    cfg, _ = _target(tmp_path)
    with pytest.raises(restore.RestoreError, match="not a valid zip"):
        restore.build_plan(backup, cfg)
    assert (Path(cfg.definitions_dir) / "a.md").read_text() == "current"


def test_conflicting_entries_refused(tmp_path: Path, source: tuple[Path, Path]) -> None:
    backup, _ = source
    cfg, _ = _target(tmp_path)
    for entries in ({"n": b"1", "n/b.md": b"2"}, {"n/b.md": b"2", "n": b"1"}):
        _swap_archive(backup, entries)
        with pytest.raises(restore.RestoreError, match="conflicting"):
            restore.build_plan(backup, cfg)
    with zipfile.ZipFile(next((backup / "definitions").glob("*.zip")), "a") as zf:
        zf.writestr("n", b"3")
    with pytest.raises(restore.RestoreError):
        restore.build_plan(backup, cfg)


def test_safety_copies_never_reuse_a_folder(
    tmp_path: Path, source: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime

    backup, _ = source
    cfg, dst = _target(tmp_path)
    monkeypatch.setattr(restore, "utcnow", lambda: datetime(2026, 1, 1, tzinfo=UTC))
    restore.apply(restore.build_plan(backup, cfg))
    restore.apply(restore.build_plan(backup, cfg))
    copies = sorted((dst / restore.SAFETY_DIR).iterdir())
    assert len(copies) == 2
    assert _marker(copies[0] / "precursor.db") == "current"
    assert _marker(copies[1] / "precursor.db") == "from-backup"


def test_truncated_blob_is_recopied_and_no_temp_left(
    tmp_path: Path, source: tuple[Path, Path]
) -> None:
    backup, _ = source
    cfg, _ = _target(tmp_path)
    broken = Path(cfg.blobs_dir, "ab", "cd", "abcd1")
    broken.parent.mkdir(parents=True)
    broken.write_bytes(b"bl")
    restore.apply(restore.build_plan(backup, cfg))
    assert broken.read_bytes() == b"blob1"
    assert not list(Path(cfg.blobs_dir).rglob("*.tmp"))


def test_relative_backup_path_works(
    tmp_path: Path,
    source: tuple[Path, Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    backup, _ = source
    cfg, dst = _target(tmp_path)
    monkeypatch.setattr(restore_cli, "get_settings", lambda: cfg)
    monkeypatch.chdir(backup.parent)
    assert restore_cli.main([backup.name, "--dry-run"]) == 0
    assert restore_cli.main([backup.name]) == 0
    assert _marker(dst / "precursor.db") == "from-backup"


def test_failure_names_the_safety_copy(
    tmp_path: Path, source: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    backup, _ = source
    cfg, dst = _target(tmp_path)

    def boom(plan: restore.Plan) -> None:
        raise restore.RestoreError("could not replace the database")

    monkeypatch.setattr(restore, "_swap_database", boom)
    with pytest.raises(restore.RestoreError, match=r"saved in .*restore-backups"):
        restore.apply(restore.build_plan(backup, cfg))
    assert _marker(dst / "precursor.db") == "current"


def test_unreadable_files_stop_the_restore_before_any_write(
    tmp_path: Path, source: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    backup, _ = source
    cfg, dst = _target(tmp_path)
    defs = Path(cfg.definitions_dir)
    defs.mkdir(parents=True, exist_ok=True)
    (defs / "keep.md").write_text("current")

    def lossy(src: Path, dest: Path, **_: object) -> backup_archive.ArchiveStats:
        dest.write_bytes(b"")
        return backup_archive.ArchiveStats(unreadable=["keep.md"])

    monkeypatch.setattr(restore, "archive_folder", lossy)
    with pytest.raises(
        restore.RestoreError, match=r"Could not read keep\.md.*nothing was restored"
    ):
        restore.apply(restore.build_plan(backup, cfg))
    assert _marker(dst / "precursor.db") == "current"
    assert (defs / "keep.md").read_text() == "current"

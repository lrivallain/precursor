"""Folder backup of canvases and local workspaces (issue #616)."""

from __future__ import annotations

import asyncio
import zipfile
from pathlib import Path

from precursor.backend.config import CANVAS_WORKSPACE_SLUG, get_settings
from precursor.backend.db import SessionLocal
from precursor.backend.models import AppSetting, Workspace
from precursor.backend.services import backup as backup_svc
from precursor.backend.services import backup_archive
from precursor.backend.services.backup import run_backup
from tests.support import init_db, set_app_setting


def _tree(root: Path, files: dict[str, bytes]) -> None:
    for rel, data in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def _names(archive: Path) -> list[str]:
    with zipfile.ZipFile(archive) as zf:
        return sorted(zf.namelist())


def test_archive_skips_big_files_gitignored_and_git_dir(tmp_path) -> None:
    src = tmp_path / "src"
    _tree(
        src,
        {
            "a.txt": b"a",
            "big.bin": b"0" * 2048,
            "app.log": b"l",
            "build/out": b"o",
            ".git/config": b"g",
            "sub/k.txt": b"k",
            "sub/d.tmp": b"t",
            "sub/.gitignore": b"*.tmp\n",
            ".gitignore": b"*.log\nbuild/\n",
        },
    )
    stats = backup_archive.archive_folder(
        src, tmp_path / "o.zip", max_file_bytes=1024, honour_gitignore=True
    )
    assert _names(tmp_path / "o.zip") == [".gitignore", "a.txt", "sub/.gitignore", "sub/k.txt"]
    assert stats.files == 4
    assert stats.too_large == ["big.bin"]
    assert stats.ignored == 3
    detail = backup_archive.describe("Canvases", stats)
    assert "big.bin" in detail
    assert "excluded by .gitignore" in detail


def test_archive_negated_rule_keeps_file(tmp_path) -> None:
    src = tmp_path / "src"
    _tree(src, {"a.log": b"a", "keep.log": b"k", ".gitignore": b"*.log\n!keep.log\n"})
    backup_archive.archive_folder(src, tmp_path / "o.zip", honour_gitignore=True)
    assert _names(tmp_path / "o.zip") == [".gitignore", "keep.log"]


def test_archive_without_options_stores_everything(tmp_path) -> None:
    src = tmp_path / "src"
    _tree(src, {"a.log": b"a", ".gitignore": b"*.log\n"})
    backup_archive.archive_folder(src, tmp_path / "o.zip")
    assert _names(tmp_path / "o.zip") == [".gitignore", "a.log"]
    assert not list(tmp_path.glob("*.tmp"))


def test_prune_archives_only_touches_its_prefix(tmp_path) -> None:
    for stamp in ("20260101-000000", "20260102-000000", "20260103-000000"):
        (tmp_path / f"canvas-{stamp}.zip").write_bytes(b"x")
    (tmp_path / "other-20260101-000000.zip").write_bytes(b"x")
    backup_archive.prune_archives(tmp_path, "canvas", 2)
    assert sorted(p.name for p in tmp_path.glob("canvas-*.zip")) == [
        "canvas-20260102-000000.zip",
        "canvas-20260103-000000.zip",
    ]
    assert (tmp_path / "other-20260101-000000.zip").exists()


def test_run_backup_sync_archives_canvas_and_workspaces(tmp_path) -> None:
    canvas = tmp_path / "canvas"
    _tree(canvas, {"1/index.html": b"<p>"})
    ws = tmp_path / "ws"
    _tree(ws, {"note.md": b"hi"})
    gone = tmp_path / "gone"
    dest = tmp_path / "dest"
    result = backup_svc._run_backup_sync(
        None,
        tmp_path / "no-blobs",
        dest,
        3,
        None,
        backup_svc.FolderJob("Canvases", canvas, "canvas", "canvas"),
        [
            backup_svc.FolderJob("Workspace Notes", ws, "workspaces/notes", "workspace-notes"),
            backup_svc.FolderJob("Workspace Gone", gone, "workspaces/gone", "workspace-gone"),
        ],
    )
    assert result.ok
    assert result.canvas_archive is not None
    assert _names(Path(result.canvas_archive)) == ["1/index.html"]
    assert len(result.workspace_archives) == 1
    assert _names(Path(result.workspace_archives[0])) == ["note.md"]
    assert "Workspace Gone skipped: folder not found" in result.detail
    assert not (dest / "workspaces" / "gone").exists()


def test_archive_leaves_out_the_excluded_folder(tmp_path) -> None:
    src = tmp_path / "src"
    _tree(src, {"a.txt": b"a", "backups/old.zip": b"z"})
    backup_archive.archive_folder(src, tmp_path / "o.zip", exclude=src / "backups")
    assert _names(tmp_path / "o.zip") == ["a.txt"]


def test_backup_without_folder_jobs_writes_no_extra_archives(tmp_path) -> None:
    dest = tmp_path / "dest"
    result = backup_svc._run_backup_sync(None, tmp_path / "no-blobs", dest, 3)
    assert result.canvas_archive is None
    assert result.workspace_archives == []
    assert not (dest / "canvas").exists()
    assert not (dest / "workspaces").exists()


async def _reset() -> None:
    from sqlalchemy import delete

    async with SessionLocal() as session:
        await session.execute(delete(Workspace))
        await session.execute(delete(AppSetting).where(AppSetting.key.like("backup_%")))
        await session.commit()


async def _add_workspaces(tmp_path: Path) -> None:
    attached = tmp_path / "attached"
    _tree(attached, {"x.txt": b"x"})
    optin = tmp_path / "optin"
    _tree(optin, {"y.txt": b"y"})
    async with SessionLocal() as session:
        session.add_all(
            [
                Workspace(name="Owned", slug="owned", kind="local"),
                Workspace(name="Attached", slug="attached", kind="local", path=str(attached)),
                Workspace(
                    name="Optin",
                    slug="optin",
                    kind="local",
                    path=str(optin),
                    backup_enabled=True,
                ),
                Workspace(name="Repo", slug="repo", kind="git", repo_url="https://x/y.git"),
                Workspace(name="Canvas", slug=CANVAS_WORKSPACE_SLUG, kind="local"),
            ]
        )
        await session.commit()


def test_folder_jobs_pick_owned_and_opted_in_local_workspaces(tmp_path) -> None:
    init_db()

    async def _run() -> None:
        await _reset()
        await _add_workspaces(tmp_path)
        async with SessionLocal() as session:
            cfg = await backup_svc.resolve_backup_config(session)
            assert cfg.canvases and cfg.local_workspaces and cfg.max_file_mb == 50
            canvas_job, jobs = await backup_svc._folder_jobs(session, cfg)
        assert canvas_job is not None
        assert canvas_job.subdir == "canvas"
        assert [j.subdir for j in jobs] == ["workspaces/optin", "workspaces/owned"]
        await _reset()

    asyncio.run(_run())


def test_toggles_turn_the_archives_off(tmp_path) -> None:
    init_db()

    async def _run() -> None:
        await _reset()
        await _add_workspaces(tmp_path)
        await set_app_setting("backup_canvases", False)
        await set_app_setting("backup_local_workspaces", False)
        async with SessionLocal() as session:
            cfg = await backup_svc.resolve_backup_config(session)
            assert await backup_svc._folder_jobs(session, cfg) == (None, [])
        await _reset()

    asyncio.run(_run())


def test_max_file_mb_is_clamped() -> None:
    init_db()

    async def _run() -> None:
        await _reset()
        await set_app_setting("backup_max_file_mb", 0)
        async with SessionLocal() as session:
            assert await backup_svc.resolve_backup_max_file_mb(session) == 1
        await set_app_setting("backup_max_file_mb", 10**9)
        async with SessionLocal() as session:
            assert await backup_svc.resolve_backup_max_file_mb(session) == 10240
        await _reset()

    asyncio.run(_run())


def test_run_backup_writes_canvas_archive(tmp_path) -> None:
    init_db()
    canvas = Path(get_settings().workspaces_dir) / CANVAS_WORKSPACE_SLUG
    _tree(canvas, {"backup-test/index.html": b"<p>"})
    dest = tmp_path / "dest"

    async def _run() -> None:
        await _reset()
        await set_app_setting("backup_enabled", True)
        await set_app_setting("backup_dir", str(dest))
        result = await run_backup(record=False)
        assert result.ok, result.detail
        assert result.canvas_archive is not None
        assert "backup-test/index.html" in _names(Path(result.canvas_archive))
        await _reset()

    try:
        asyncio.run(_run())
    finally:
        (canvas / "backup-test" / "index.html").unlink(missing_ok=True)


def test_last_run_detail_is_recorded(tmp_path) -> None:
    init_db()
    dest = tmp_path / "dest"

    async def _run() -> None:
        await _reset()
        await set_app_setting("backup_enabled", True)
        await set_app_setting("backup_dir", str(dest))
        result = await run_backup()
        assert result.ok, result.detail
        async with SessionLocal() as session:
            status = await backup_svc.resolve_backup_status(session)
        assert status["backup_last_detail"] == result.detail
        await _reset()

    asyncio.run(_run())


def test_gitignore_negation_does_not_cross_directories(tmp_path) -> None:
    src = tmp_path / "src"
    _tree(
        src,
        {
            ".gitignore": b"*.env\n!examples/*.env\n",
            "root.env": b"s",
            "examples/ok.env": b"o",
            "examples/private/secret.env": b"s",
        },
    )
    backup_archive.archive_folder(src, tmp_path / "o.zip", honour_gitignore=True)
    assert _names(tmp_path / "o.zip") == [".gitignore", "examples/ok.env"]


def test_gitignore_star_stays_in_one_segment_and_double_star_crosses(tmp_path) -> None:
    src = tmp_path / "src"
    _tree(
        src,
        {
            ".gitignore": b"/docs/*.md\n**/cache/\nlogs/**\n",
            "docs/a.md": b"a",
            "docs/sub/b.md": b"b",
            "x/y/cache/f": b"c",
            "logs/1/2.txt": b"l",
            "keep.txt": b"k",
        },
    )
    backup_archive.archive_folder(src, tmp_path / "o.zip", honour_gitignore=True)
    assert _names(tmp_path / "o.zip") == [".gitignore", "docs/sub/b.md", "keep.txt"]


def test_unreadable_gitignore_fails_the_folder_not_the_run(tmp_path, monkeypatch) -> None:
    src = tmp_path / "ws"
    _tree(src, {".gitignore": b"secret\n", "secret": b"s", "a.txt": b"a"})
    good = tmp_path / "good"
    _tree(good, {"b.txt": b"b"})
    real = Path.read_text

    def _read(self, *args, **kwargs):
        if self.name == ".gitignore" and self.parent == src:
            raise PermissionError("locked")
        return real(self, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", _read)
    dest = tmp_path / "dest"
    result = backup_svc._run_backup_sync(
        None,
        tmp_path / "no-blobs",
        dest,
        3,
        None,
        None,
        [
            backup_svc.FolderJob("Workspace Bad", src, "workspaces/bad", "workspace-bad"),
            backup_svc.FolderJob("Workspace Good", good, "workspaces/good", "workspace-good"),
        ],
    )
    assert result.ok
    assert "Workspace Bad failed" in result.detail
    assert len(result.workspace_archives) == 1
    assert not list((dest / "workspaces" / "bad").glob("*.zip"))
    assert not list((dest / "workspaces" / "bad").glob("*.tmp"))


def test_a_folder_that_is_or_sits_inside_the_backup_folder_is_skipped(tmp_path) -> None:
    dest = tmp_path / "dest"
    _tree(dest, {"x.txt": b"x", "inner/y.txt": b"y"})
    jobs = [
        backup_svc.FolderJob("Workspace Same", dest, "workspaces/same", "workspace-same"),
        backup_svc.FolderJob(
            "Workspace Inner", dest / "inner", "workspaces/inner", "workspace-inner"
        ),
    ]
    result = backup_svc._run_backup_sync(None, tmp_path / "no-blobs", dest, 3, None, None, jobs)
    assert result.workspace_archives == []
    assert result.detail.count("skipped: it is the backup folder or inside it") == 2
    assert not (dest / "workspaces").exists()


def test_a_source_containing_the_backup_folder_leaves_it_out(tmp_path) -> None:
    src = tmp_path / "ws"
    _tree(src, {"a.txt": b"a"})
    dest = src / "backups"
    job = backup_svc.FolderJob("Workspace Outer", src, "workspaces/outer", "workspace-outer")
    first = backup_svc._run_backup_sync(None, tmp_path / "nb", dest, 3, None, None, [job])
    second = backup_svc._run_backup_sync(None, tmp_path / "nb", dest, 3, None, None, [job])
    assert _names(Path(second.workspace_archives[0])) == ["a.txt"]
    assert first.ok


def test_definitions_coverage_is_only_for_the_folder_or_inside_it(tmp_path, monkeypatch) -> None:
    defs = tmp_path / "notes" / "defs"
    defs.mkdir(parents=True)
    monkeypatch.setattr(get_settings(), "definitions_dir", str(defs))
    assert backup_svc._covered_by_definitions(defs)
    assert backup_svc._covered_by_definitions(defs / "agents")
    # A workspace that merely contains the definitions has other files to back up.
    assert not backup_svc._covered_by_definitions(tmp_path / "notes")
    assert not backup_svc._covered_by_definitions(tmp_path / "elsewhere")

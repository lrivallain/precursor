"""A stored path of another system is never taken for a local one (#708).

On Windows, a Mac's ``/Users/me/...`` has no drive: ``Path`` reads it as
drive-relative and finds it on the current drive when a folder of that name is
there. ``workspace_paths._NATIVE`` is swapped for ``PureWindowsPath`` so these
run on any runner; a path's POSIX form (``_posix_form``) exists here, as in the
case the issue reports.
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections.abc import Iterator
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest
from fastapi.testclient import TestClient

from precursor.backend.db import SessionLocal
from precursor.backend.main import create_app
from precursor.backend.models import Workspace
from precursor.backend.services import workspace_paths
from precursor.backend.services.workspace_paths import browse_root, local_folder, workspace_root
from tests.support import init_db, set_app_setting


@pytest.fixture
def on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(workspace_paths, "_NATIVE", PureWindowsPath)


class _Elsewhere(PurePosixPath):
    """No path is absolute: every stored folder reads as another system's."""

    def is_absolute(self) -> bool:
        return False


def _posix_form(path: Path) -> str:
    """``path`` as a Mac or Linux machine would store it (no drive)."""
    return "/" + path.relative_to(path.anchor).as_posix()


@pytest.mark.usefixtures("on_windows")
def test_a_posix_path_is_not_a_folder_of_windows(tmp_path: Path) -> None:
    assert local_folder("/Users/me/OneDrive - Microsoft/Documents/Precursor") is None
    assert local_folder(_posix_form(tmp_path)) is None
    assert local_folder("C:\\Users\\me\\Backups") is not None


def test_a_windows_path_is_not_a_folder_of_posix(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(workspace_paths, "_NATIVE", PurePosixPath)
    assert local_folder("C:\\Users\\me\\Backups") is None


def test_home_and_absolute_paths_are_local(tmp_path: Path) -> None:
    assert local_folder(str(tmp_path)) == tmp_path
    # Kept verbatim: a folder whose name ends in a space is not its sibling.
    spaced = local_folder(f"{tmp_path / 'notes'} ")
    assert spaced is not None and spaced.name == "notes "
    assert local_folder("~") == Path.home()
    assert local_folder("relative/folder") is None


@pytest.mark.usefixtures("on_windows")
def test_a_foreign_attached_folder_is_missing_and_unwritable(tmp_path: Path) -> None:
    ws = Workspace(slug="notes", name="Notes", path=_posix_form(tmp_path), subdir="docs")
    root = workspace_root(ws)
    assert not root.exists() and not browse_root(ws).is_dir()
    with pytest.raises(OSError):
        (browse_root(ws) / "a.md").parent.mkdir(parents=True, exist_ok=True)
    assert not (tmp_path / "docs").exists()
    # A workspace of Precursor's own keeps its folder under workspaces_dir.
    assert workspace_root(Workspace(slug="own", name="Own")).name == "own"


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app(), base_url="http://127.0.0.1") as c:
        yield c


def test_a_foreign_attached_folder_is_shown_missing(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "notes"
    folder.mkdir()
    (folder / "a.md").write_text("hello", encoding="utf-8")
    ws = client.post("/api/workspaces/attach", json={"path": str(folder)}).json()
    monkeypatch.setattr(workspace_paths, "_NATIVE", _Elsewhere)

    listed = next(w for w in client.get("/api/workspaces").json() if w["id"] == ws["id"])
    assert listed["folder_missing"] is True
    assert client.get(f"/api/workspaces/{ws['id']}/local-path").status_code == 409
    assert (
        client.get(f"/api/workspaces/{ws['id']}/file", params={"path": "a.md"}).status_code == 404
    )
    assert client.get(f"/api/workspaces/{ws['id']}/files").json() == []
    monkeypatch.undo()
    client.delete(f"/api/workspaces/{ws['id']}")
    assert (folder / "a.md").is_file()


@pytest.mark.usefixtures("on_windows")
def test_restore_warns_about_paths_of_another_system(tmp_path: Path) -> None:
    from precursor.backend.services import restore

    # Both exist on this drive: only the system they belong to gives them away.
    foreign = _posix_form(tmp_path)
    con = sqlite3.connect(tmp_path / "snap.db")
    try:
        con.execute("CREATE TABLE app_settings (key TEXT, value TEXT)")
        con.execute("CREATE TABLE workspaces (name TEXT, path TEXT, subdir TEXT)")
        con.execute("INSERT INTO app_settings VALUES ('backup_dir', ?)", (f'"{foreign}"',))
        con.execute("INSERT INTO workspaces VALUES ('notes', ?, 'docs')", (foreign,))
        warnings = restore._machine_warnings(con)
    finally:
        con.close()
    assert warnings == [
        f"The backup folder setting points at {foreign}, a path of another system.",
        f"Workspace 'notes' is attached to {foreign}, a path of another system;"
        " point it at its folder here with Change folder… in Files.",
    ]


@pytest.mark.usefixtures("on_windows")
def test_backup_refuses_a_folder_of_another_system(tmp_path: Path) -> None:
    from precursor.backend.services import backup

    init_db()
    foreign = _posix_form(tmp_path / "backups")

    async def _run() -> backup.BackupResult:
        await set_app_setting("backup_enabled", True)
        await set_app_setting("backup_dir", foreign)
        try:
            result = await backup.run_backup()
            async with SessionLocal() as session:
                status = await backup.resolve_backup_status(session)
        finally:
            await set_app_setting("backup_dir", "")
            await set_app_setting("backup_enabled", False)
        assert (status["backup_last_status"], status["backup_last_error"]) == (
            "error",
            result.detail,
        )
        return result

    result = asyncio.run(_run())
    assert (result.ok, result.status) == (False, "error")
    assert foreign in result.detail and "Settings → Backup" in result.detail
    assert not (tmp_path / "backups").exists()

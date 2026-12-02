"""Attaching an existing folder as a workspace: in place, local-only, never deleted."""

from __future__ import annotations

import subprocess
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from precursor.backend.config import get_settings
from precursor.backend.main import create_app
from precursor.backend.services import workspace_git as git
from precursor.backend.services.workspaces import WorkspaceError, check_attachable


@pytest.fixture
def client() -> Iterator[TestClient]:
    # A local caller: require_local wants a request addressed to localhost.
    with TestClient(create_app(), base_url="http://127.0.0.1") as c:
        yield c


def _folder(tmp_path: Path) -> Path:
    folder = tmp_path / f"notes-{uuid.uuid4().hex[:6]}"
    (folder / "sub").mkdir(parents=True)
    (folder / "a.md").write_text("hello", encoding="utf-8")
    return folder


def test_a_folder_is_browsed_in_place_and_survives_removal(
    client: TestClient, tmp_path: Path
) -> None:
    folder = _folder(tmp_path)
    resp = client.post("/api/workspaces/attach", json={"path": str(folder)})
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["kind"] == "local" and body["name"] == folder.name
    assert body["path"] == str(folder.resolve())
    ws_id = body["id"]

    files = client.get(f"/api/workspaces/{ws_id}/files").json()
    assert {f["path"] for f in files} >= {"a.md", "sub"}
    local = client.get(f"/api/workspaces/{ws_id}/local-path").json()["path"]
    assert Path(local) == folder.resolve()
    write = client.put(
        f"/api/workspaces/{ws_id}/file", params={"path": "a.md"}, json={"content": "edited"}
    )
    assert write.status_code == 200, write.text
    assert (folder / "a.md").read_text(encoding="utf-8") == "edited"

    assert client.delete(f"/api/workspaces/{ws_id}").status_code == 204
    assert (folder / "a.md").is_file() and (folder / "sub").is_dir()


def test_the_same_folder_cannot_be_attached_twice(client: TestClient, tmp_path: Path) -> None:
    folder = _folder(tmp_path)
    first = client.post("/api/workspaces/attach", json={"path": str(folder), "name": "Notes"})
    assert first.status_code == 201 and first.json()["name"] == "Notes"
    again = client.post("/api/workspaces/attach", json={"path": str(folder) + "/"})
    assert again.status_code == 400 and "already" in again.json()["detail"]
    client.delete(f"/api/workspaces/{first.json()['id']}")


@pytest.mark.skipif(not git.git_available(), reason="git not installed")
def test_a_git_repository_becomes_a_git_workspace(client: TestClient, tmp_path: Path) -> None:
    folder = _folder(tmp_path)
    subprocess.run(["git", "init", "-q", "-b", "trunk", str(folder)], check=True)
    body = client.post("/api/workspaces/attach", json={"path": str(folder)}).json()
    assert body["kind"] == "git" and body["branch"] == "trunk"
    status = client.get(f"/api/workspaces/{body['id']}/git/status")
    assert status.status_code == 200, status.text
    client.delete(f"/api/workspaces/{body['id']}")
    assert (folder / ".git").is_dir()


@pytest.mark.skipif(not git.git_available(), reason="git not installed")
def test_a_folder_inside_a_repository_is_scoped_within_it(
    client: TestClient, tmp_path: Path
) -> None:
    repo = _folder(tmp_path)
    subprocess.run(["git", "init", "-q", "-b", "trunk", str(repo)], check=True)
    (repo / "sub" / "b.md").write_text("b", encoding="utf-8")
    body = client.post("/api/workspaces/attach", json={"path": str(repo / "sub")}).json()
    assert body["kind"] == "git" and body["branch"] == "trunk"
    assert body["path"] == str(repo.resolve()) and body["subdir"] == "sub"
    assert body["name"] == "sub"
    files = client.get(f"/api/workspaces/{body['id']}/files").json()
    assert [f["path"] for f in files] == ["b.md"]

    # The repository itself and the same folder again are different scopes.
    again = client.post("/api/workspaces/attach", json={"path": str(repo / "sub")})
    assert again.status_code == 400
    whole = client.post("/api/workspaces/attach", json={"path": str(repo)})
    assert whole.status_code == 201 and whole.json()["subdir"] is None
    for ws_id in (body["id"], whole.json()["id"]):
        client.delete(f"/api/workspaces/{ws_id}")
    assert (repo / "sub" / "b.md").is_file()


def test_a_paired_phone_cannot_attach(client: TestClient, tmp_path: Path) -> None:
    folder = _folder(tmp_path)
    resp = client.post(
        "/api/workspaces/attach",
        json={"path": str(folder)},
        headers={"X-Forwarded-For": "203.0.113.9"},
    )
    assert resp.status_code == 404


def test_bad_folders_are_refused(tmp_path: Path) -> None:
    data = Path(get_settings().data_dir).resolve()
    for raw in ["", "relative/dir", str(tmp_path / "missing"), "/", str(data), str(data.parent)]:
        with pytest.raises(WorkspaceError):
            check_attachable(raw)
    (tmp_path / "file.txt").write_text("x", encoding="utf-8")
    with pytest.raises(WorkspaceError):
        check_attachable(str(tmp_path / "file.txt"))
    assert check_attachable(str(tmp_path)) == tmp_path.resolve()


async def test_a_deliverable_in_an_attached_folder_is_found(tmp_path: Path) -> None:
    from precursor.backend.db import SessionLocal, init_db
    from precursor.backend.services import step_evidence
    from precursor.backend.services.workspaces import attach_folder

    # Inside a hidden folder, scoped to a repository's subfolder: the link is
    # relative to that subfolder, and only the part inside the root is judged.
    repo = tmp_path / ".hidden" / "repo"
    (repo / "docs").mkdir(parents=True)
    page = repo / "docs" / "brief.html"
    page.write_text("<html><body><h1>Brief</h1></body></html>", encoding="utf-8")
    if git.git_available():
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
    await init_db()
    async with SessionLocal() as session:
        ws = await attach_folder(session, path=str(repo / "docs"))
        link = f"/ws/{ws.slug}/brief.html"
        assert await step_evidence.on_disk(session, [f"Saved to {link}"]) == [link]
        ev = await step_evidence.collect(
            session, texts=[link], chat_ids=[], ask="", with_trace=False
        )
        await session.delete(ws)
        await session.commit()
    assert ev.cap is None
    assert any("File exists" in c.label for c in ev.checks)
    assert page.is_file()

"""Pointing an attached workspace at another folder: same id and slug, local-only (#709)."""

from __future__ import annotations

import shutil
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from precursor.backend.config import get_settings
from precursor.backend.main import create_app
from precursor.backend.services import workspace_git as git
from tests.git_support import isolate_git, run, seed_bare_remote

needs_git = pytest.mark.skipif(not git.git_available(), reason="git not installed")


@pytest.fixture
def client() -> Iterator[TestClient]:
    # A local caller: require_local wants a request addressed to localhost.
    with TestClient(create_app(), base_url="http://127.0.0.1") as c:
        yield c


def _folder(tmp_path: Path, text: str = "hello") -> Path:
    folder = tmp_path / f"notes-{uuid.uuid4().hex[:6]}"
    folder.mkdir(parents=True)
    (folder / "a.md").write_text(text, encoding="utf-8")
    return folder


def _attach(client: TestClient, folder: Path) -> dict:
    resp = client.post("/api/workspaces/attach", json={"path": str(folder)})
    assert resp.status_code == 201, resp.text
    return resp.json()


def _listed(client: TestClient, ws_id: int) -> dict:
    return next(w for w in client.get("/api/workspaces").json() if w["id"] == ws_id)


def _repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A clone at ``tmp_path/repo`` on ``main``, with this test's own git config."""
    isolate_git(monkeypatch, tmp_path / "gitconfig")
    (remote := tmp_path / "remote").mkdir()
    repo = tmp_path / "repo"
    run(tmp_path, "clone", "--quiet", seed_bare_remote(remote).as_uri(), str(repo))
    return repo


def test_a_moved_folder_is_shown_missing_and_repointed_in_place(
    client: TestClient, tmp_path: Path
) -> None:
    old = _folder(tmp_path)
    ws = _attach(client, old)
    assert _listed(client, ws["id"])["folder_missing"] is False

    new = tmp_path / f"moved-{uuid.uuid4().hex[:6]}"
    shutil.move(str(old), str(new))
    (new / "a.md").write_text("moved", encoding="utf-8")
    assert _listed(client, ws["id"])["folder_missing"] is True

    resp = client.post(f"/api/workspaces/{ws['id']}/relocate", json={"path": str(new)})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert (body["id"], body["slug"], body["name"]) == (ws["id"], ws["slug"], ws["name"])
    assert body["path"] == str(new.resolve()) and body["kind"] == "local"
    assert _listed(client, ws["id"])["folder_missing"] is False
    read = client.get(f"/api/workspaces/{ws['id']}/file", params={"path": "a.md"})
    assert read.json()["content"] == "moved"
    client.delete(f"/api/workspaces/{ws['id']}")
    assert (new / "a.md").is_file()


def test_bad_targets_are_refused(client: TestClient, tmp_path: Path) -> None:
    ws = _attach(client, _folder(tmp_path))
    other = _attach(client, _folder(tmp_path))
    data = Path(get_settings().data_dir).resolve()
    for raw in ["relative/dir", str(tmp_path / "missing"), str(data), other["path"]]:
        resp = client.post(f"/api/workspaces/{ws['id']}/relocate", json={"path": raw})
        assert resp.status_code == 400, raw
    # The workspace's own folder is not "taken".
    same = client.post(f"/api/workspaces/{ws['id']}/relocate", json={"path": ws["path"]})
    assert same.status_code == 200, same.text
    missing = client.post("/api/workspaces/999999/relocate", json={"path": str(tmp_path)})
    assert missing.status_code == 404
    for w in (ws, other):
        client.delete(f"/api/workspaces/{w['id']}")


def test_a_workspace_precursor_created_keeps_its_folder(client: TestClient, tmp_path: Path) -> None:
    created = client.post("/api/workspaces", json={"name": "Scratch", "kind": "local"}).json()
    resp = client.post(f"/api/workspaces/{created['id']}/relocate", json={"path": str(tmp_path)})
    assert resp.status_code == 400
    assert "existing folder" in resp.json()["detail"]
    client.delete(f"/api/workspaces/{created['id']}")


def test_a_paired_phone_cannot_change_the_folder(client: TestClient, tmp_path: Path) -> None:
    ws = _attach(client, _folder(tmp_path))
    resp = client.post(
        f"/api/workspaces/{ws['id']}/relocate",
        json={"path": str(_folder(tmp_path))},
        headers={"X-Forwarded-For": "203.0.113.9"},
    )
    assert resp.status_code == 404
    assert _listed(client, ws["id"])["path"] == ws["path"]
    client.delete(f"/api/workspaces/{ws['id']}")


@needs_git
def test_a_folder_in_a_repository_makes_it_a_git_workspace(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path, monkeypatch)
    (repo / "sub").mkdir()
    ws = _attach(client, _folder(tmp_path))

    body = client.post(f"/api/workspaces/{ws['id']}/relocate", json={"path": str(repo / "sub")})
    assert body.status_code == 200, body.text
    moved = body.json()
    assert moved["kind"] == "git" and moved["branch"] == "main"
    assert moved["path"] == str(repo.resolve()) and moved["subdir"] == "sub"

    plain = _folder(tmp_path)
    local = client.post(f"/api/workspaces/{ws['id']}/relocate", json={"path": str(plain)}).json()
    assert local["kind"] == "local" and local["subdir"] is None
    client.delete(f"/api/workspaces/{ws['id']}")


@needs_git
def test_a_folder_in_a_repository_keeps_its_scope_when_the_repository_moves(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    repo = _repo(tmp_path, monkeypatch)
    (repo / "notes").mkdir()
    (repo / "notes" / "x.md").write_text("x", encoding="utf-8")
    ws = _attach(client, repo / "notes")
    assert ws["subdir"] == "notes"

    # The repository stays, the attached folder within it goes: still missing.
    (repo / "notes").rename(repo / "renamed")
    assert _listed(client, ws["id"])["folder_missing"] is True
    (repo / "renamed").rename(repo / "notes")

    moved_repo = tmp_path / "elsewhere"
    shutil.move(str(repo), str(moved_repo))
    assert _listed(client, ws["id"])["folder_missing"] is True
    body = client.post(
        f"/api/workspaces/{ws['id']}/relocate", json={"path": str(moved_repo / "notes")}
    ).json()
    assert body["path"] == str(moved_repo.resolve()) and body["subdir"] == "notes"
    files = client.get(f"/api/workspaces/{ws['id']}/files").json()
    assert [f["path"] for f in files] == ["x.md"]
    client.delete(f"/api/workspaces/{ws['id']}")

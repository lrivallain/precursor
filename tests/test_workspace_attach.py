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
from tests.git_support import isolate_git, run, seed_bare_remote, write_text

needs_git = pytest.mark.skipif(not git.git_available(), reason="git not installed")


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


# --- An attached checkout syncs with its own upstream ---------------------------


def _remote(tmp_path: Path) -> str:
    (root := tmp_path / "remote").mkdir()
    return seed_bare_remote(root).as_uri()


def _push_theirs(remote: str, tmp_path: Path) -> None:
    """Someone else pushes ``b.md`` to the remote's ``main``."""
    theirs = tmp_path / "theirs"
    run(tmp_path, "clone", "--quiet", remote, str(theirs))
    write_text(theirs / "b.md", "b\n")
    run(theirs, "add", "-A")
    run(theirs, "commit", "-m", "Theirs")
    run(theirs, "push", "origin", "HEAD")


def _tracking_main(remote: str, tmp_path: Path) -> Path:
    """A checkout whose local ``work`` follows ``origin/main``."""
    repo = tmp_path / "ws"
    run(tmp_path, "clone", "--quiet", remote, str(repo))
    run(repo, "switch", "-c", "work", "--track", "origin/main")
    return repo


@needs_git
async def test_a_branch_syncs_with_its_differently_named_upstream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    isolate_git(monkeypatch, tmp_path / "gitconfig")
    remote = _remote(tmp_path)
    repo = _tracking_main(remote, tmp_path)
    assert await git.upstream(repo, "work") == ("origin", "main")
    _push_theirs(remote, tmp_path)
    ok, _ = await git.pull(repo, "work", None)
    assert ok and (repo / "b.md").is_file()

    write_text(repo / "a.md", "a\n")
    await git.commit_all(repo, "Ours")
    ok, _ = await git.push(repo, "work", None)
    assert ok and "refs/heads/work" not in run(repo, "ls-remote", "--heads", "origin")
    assert run(repo, "rev-parse", "HEAD") == run(repo, "rev-parse", "origin/main")


@needs_git
async def test_a_diverged_branch_merges_its_upstream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    isolate_git(monkeypatch, tmp_path / "gitconfig")
    remote = _remote(tmp_path)
    repo = _tracking_main(remote, tmp_path)
    _push_theirs(remote, tmp_path)
    write_text(repo / "a.md", "a\n")
    await git.commit_all(repo, "Ours")
    ok, _ = await git.pull(repo, "work", None)
    assert not ok  # diverged: the app offers a merge

    clean, _ = await git.merge(repo, "work", None)
    assert clean and (repo / "a.md").is_file() and (repo / "b.md").is_file()
    assert run(repo, "rev-parse", "HEAD^2") == run(repo, "rev-parse", "origin/main")
    assert run(repo, "rev-parse", "--verify", "--quiet", "origin/work", check=False) == ""


@needs_git
def test_a_checkout_of_a_renamed_remote_fetches_and_pulls(
    client: TestClient, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    isolate_git(monkeypatch, tmp_path / "gitconfig")
    remote = _remote(tmp_path)
    repo = tmp_path / "ws"
    run(tmp_path, "clone", "--quiet", "--origin", "team", remote, str(repo))
    _push_theirs(remote, tmp_path)
    ws = client.post("/api/workspaces/attach", json={"path": str(repo)}).json()
    st = client.get(f"/api/workspaces/{ws['id']}/git/status").json()
    assert st["upstream"] == "team/main"

    fetched = client.post(f"/api/workspaces/{ws['id']}/git/fetch").json()
    assert fetched["ok"] and fetched["status"]["behind"] == 1
    pulled = client.post(f"/api/workspaces/{ws['id']}/git/pull").json()
    assert pulled["ok"], pulled["detail"]
    assert (repo / "b.md").is_file()
    client.delete(f"/api/workspaces/{ws['id']}")


@needs_git
async def test_a_branch_tracking_a_local_one_stays_unpublished(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    isolate_git(monkeypatch, tmp_path / "gitconfig")
    repo = tmp_path / "ws"
    run(tmp_path, "clone", "--quiet", _remote(tmp_path), str(repo))
    run(repo, "switch", "-c", "draft", "--track", "main")
    assert (await git.status(repo)).upstream is None
    assert {b.name: b.upstream for b in (await git.branches(repo, None)).local} == {
        "main": "origin/main",
        "draft": None,
    }


@needs_git
async def test_a_local_branch_named_origin_is_not_an_upstream(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    isolate_git(monkeypatch, tmp_path / "gitconfig")
    repo = tmp_path / "ws"
    run(tmp_path, "clone", "--quiet", _remote(tmp_path), str(repo))
    run(repo, "branch", "origin")
    run(repo, "switch", "-c", "draft", "--no-track", "refs/heads/origin")
    run(repo, "config", "branch.draft.remote", ".")
    run(repo, "config", "branch.draft.merge", "refs/heads/origin")
    st = await git.status(repo)
    assert (st.branch, st.upstream, st.ahead) == ("draft", None, None)


@needs_git
async def test_a_renamed_only_remote_publishes_lists_and_switches(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    isolate_git(monkeypatch, tmp_path / "gitconfig")
    remote = _remote(tmp_path)
    theirs = tmp_path / "theirs"
    run(tmp_path, "clone", "--quiet", remote, str(theirs))
    run(theirs, "push", "origin", "HEAD:refs/heads/shared")
    repo = tmp_path / "ws"
    run(tmp_path, "clone", "--quiet", "--origin", "team", "--single-branch", remote, str(repo))
    assert await git.default_remote(repo) == "team"

    run(repo, "switch", "-c", "draft")
    write_text(repo / "d.md", "d\n")
    await git.commit_all(repo, "Draft")
    ok, detail = await git.push(repo, "draft", None)
    assert ok and "to team" in detail
    assert (await git.status(repo)).upstream == "team/draft"

    assert "shared" in (await git.branches(repo, None)).remote
    await git.switch(repo, "shared", None)
    assert (await git.status(repo)).upstream == "team/shared"


def test_the_github_token_only_goes_to_github() -> None:
    args = git._auth_args("secret")
    assert args[0] == "-c" and args[1].startswith("http.https://github.com/.extraheader=")
    assert git._auth_args(None) == []


@needs_git
async def test_a_branch_named_like_the_upstream_does_not_shadow_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    isolate_git(monkeypatch, tmp_path / "gitconfig")
    remote = _remote(tmp_path)
    repo = _tracking_main(remote, tmp_path)
    run(repo, "branch", "origin/main", "HEAD")  # a stale local branch, same short name
    _push_theirs(remote, tmp_path)
    write_text(repo / "a.md", "a\n")
    await git.commit_all(repo, "Ours")
    clean, _ = await git.merge(repo, "work", None)
    assert clean and (repo / "b.md").is_file()


def test_evidence_in_a_nested_attached_folder_is_judged_from_the_deepest_root(
    tmp_path: Path,
) -> None:
    from precursor.backend.services import step_evidence

    outer = tmp_path / "outer"
    inner = outer / ".cache" / "inner"
    inner.mkdir(parents=True)
    page = inner / "brief.md"
    page.write_text("# Brief\n", encoding="utf-8")
    roots = {"outer": outer, "inner": inner}
    ev = step_evidence.inspect_file(str(page), produced=True, asked=None, roots=roots)
    assert ev.files == [str(page.resolve())]

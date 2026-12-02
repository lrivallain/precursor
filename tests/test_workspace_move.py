"""Moving files across workspaces: the move, its refusals and the redirects (#557)."""

from __future__ import annotations

from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient

from precursor.backend.config import get_settings
from precursor.backend.main import create_app
from precursor.backend.services import workspace_move
from tests.support import local_workspace


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        yield c


def _move(client: TestClient, src: dict, path: str, dst: dict, target: str):
    return client.post(
        f"/api/workspaces/{src['id']}/move",
        json={"path": path, "target_workspace_id": dst["id"], "target_path": target},
    )


def _resolve(client: TestClient, slug: str, path: str) -> dict:
    resp = client.get("/api/workspaces/resolve", params={"slug": slug, "path": path})
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_a_file_moves_and_its_old_place_redirects(client: TestClient) -> None:
    a, a_root = local_workspace(client, **{"notes__a.md": "hello"})
    b, b_root = local_workspace(client)
    resp = _move(client, a, "notes/a.md", b, "kept/a.md")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["node"] == {**body["node"], "path": "kept/a.md", "type": "file"}
    assert (body["slug"], body["moved"]) == (b["slug"], 1)
    assert not (a_root / "notes/a.md").exists()
    assert (b_root / "kept/a.md").read_text(encoding="utf-8") == "hello"
    found = _resolve(client, a["slug"], "notes/a.md")
    assert found == {
        "status": "moved",
        "workspace_id": b["id"],
        "slug": b["slug"],
        "path": "kept/a.md",
    }
    assert _resolve(client, b["slug"], "kept/a.md")["status"] == "here"
    raw = client.get(f"/raw/{a['slug']}/notes/a.md?v=3", follow_redirects=False)
    assert raw.status_code == 307
    assert raw.headers["location"] == f"/raw/{b['slug']}/kept/a.md?v=3"
    assert client.get(f"/raw/{a['slug']}/notes/a.md").text == "hello"


def test_a_folder_moves_with_everything_in_it(client: TestClient) -> None:
    a, _ = local_workspace(client, **{"f__x.md": "x", "f__sub__y.md": "y"})
    b, b_root = local_workspace(client)
    resp = _move(client, a, "f", b, "g")
    assert resp.status_code == 200, resp.text
    assert resp.json()["moved"] == 2 and resp.json()["node"]["type"] == "dir"
    assert (b_root / "g/sub/y.md").read_text(encoding="utf-8") == "y"
    assert _resolve(client, a["slug"], "f/sub/y.md")["path"] == "g/sub/y.md"


def test_refusals_change_nothing(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    a, a_root = local_workspace(client, **{"a.md": "a", "defs__x.yaml": "x"})
    b, _ = local_workspace(client, **{"a.md": "other"})
    canvas = client.get("/api/canvas/workspace").json()
    assert _move(client, a, "a.md", b, "a.md").status_code == 409
    assert _move(client, a, "nope.md", b, "nope.md").status_code == 404
    assert _move(client, a, "../x", b, "x").status_code == 400
    assert _move(client, a, "a.md", canvas, "a.md").status_code == 400
    monkeypatch.setattr(get_settings(), "definitions_dir", str(a_root / "defs"))
    assert _move(client, a, "defs", b, "defs").status_code == 409
    monkeypatch.setattr(workspace_move, "MAX_MOVE_FILES", 0)
    assert _move(client, a, "a.md", b, "z.md").status_code == 400
    assert (a_root / "a.md").read_text(encoding="utf-8") == "a"
    assert _resolve(client, a["slug"], "a.md")["status"] == "here"


def test_a_running_reply_using_the_file_blocks_the_move(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, a_root = local_workspace(client, **{"a.md": "a"})
    b, _ = local_workspace(client)
    chat_id = client.post("/api/chats", json={"title": "Busy"}).json()["id"]
    client.post(f"/api/chats/{chat_id}/artifacts", json={"workspace_id": a["id"], "path": "a.md"})
    monkeypatch.setattr(workspace_move, "running_turns", lambda: [("chat", chat_id)])
    resp = _move(client, a, "a.md", b, "a.md")
    assert resp.status_code == 409 and "reply" in resp.json()["detail"]
    assert (a_root / "a.md").exists()


def test_artifacts_follow_the_move(client: TestClient) -> None:
    a, _ = local_workspace(client, **{"a.md": "a"})
    b, _ = local_workspace(client, **{"other.md": "o"})
    chat_id = client.post("/api/chats", json={"title": "Art"}).json()["id"]
    url = f"/api/chats/{chat_id}/artifacts"
    client.post(url, json={"workspace_id": a["id"], "path": "a.md"})
    assert _move(client, a, "a.md", b, "moved.md").status_code == 200
    listed = client.get(url).json()
    assert [(x["workspace_slug"], x["path"], x["exists"]) for x in listed] == [
        (b["slug"], "moved.md", True)
    ]


def test_chains_compress_and_moving_back_leaves_no_loop(client: TestClient) -> None:
    a, _ = local_workspace(client, **{"a.md": "a"})
    b, _ = local_workspace(client)
    c, _ = local_workspace(client)
    assert _move(client, a, "a.md", b, "b.md").status_code == 200
    assert _move(client, b, "b.md", c, "c.md").status_code == 200
    assert _resolve(client, a["slug"], "a.md")["path"] == "c.md"
    assert _resolve(client, b["slug"], "b.md")["path"] == "c.md"
    assert _move(client, c, "c.md", a, "a.md").status_code == 200
    assert _resolve(client, a["slug"], "a.md")["status"] == "here"
    assert _resolve(client, c["slug"], "c.md") == {
        **_resolve(client, c["slug"], "c.md"),
        "path": "a.md",
    }


def test_renames_in_the_app_are_followed_but_outside_ones_read_as_missing(
    client: TestClient,
) -> None:
    a, _ = local_workspace(client, **{"a.md": "a"})
    b, b_root = local_workspace(client)
    _move(client, a, "a.md", b, "a.md")
    renamed = client.post(
        f"/api/workspaces/{b['id']}/rename", json={"path": "a.md", "new_path": "r.md"}
    )
    assert renamed.status_code == 200, renamed.text
    assert _resolve(client, a["slug"], "a.md")["path"] == "r.md"
    (b_root / "r.md").rename(b_root / "outside.md")
    found = _resolve(client, a["slug"], "a.md")
    assert (found["status"], found["slug"], found["path"]) == ("missing", b["slug"], "r.md")
    assert client.get(f"/raw/{a['slug']}/a.md", follow_redirects=False).status_code == 404


def test_a_real_file_at_the_old_place_wins(client: TestClient) -> None:
    a, a_root = local_workspace(client, **{"a.md": "first"})
    b, _ = local_workspace(client)
    _move(client, a, "a.md", b, "a.md")
    (a_root / "a.md").write_text("second", encoding="utf-8")
    assert _resolve(client, a["slug"], "a.md")["status"] == "here"
    assert client.get(f"/raw/{a['slug']}/a.md").text == "second"


def test_noncanonical_spellings_record_the_right_places(client: TestClient) -> None:
    a, _ = local_workspace(client, **{"f__x.md": "x"})
    b, b_root = local_workspace(client)
    assert _move(client, a, "./f", b, "./g").status_code == 200
    assert (b_root / "g/x.md").is_file()
    assert _resolve(client, a["slug"], "f/x.md")["path"] == "g/x.md"
    renamed = client.post(
        f"/api/workspaces/{b['id']}/rename", json={"path": "./g", "new_path": "kept"}
    )
    assert renamed.status_code == 200, renamed.text
    assert _resolve(client, a["slug"], "f/x.md")["path"] == "kept/x.md"


def test_a_rename_onto_itself_keeps_the_attachment(client: TestClient) -> None:
    a, _ = local_workspace(client, **{"a.md": "a"})
    chat_id = client.post("/api/chats", json={"title": "Same"}).json()["id"]
    url = f"/api/chats/{chat_id}/artifacts"
    client.post(url, json={"workspace_id": a["id"], "path": "a.md"})
    same = client.post(
        f"/api/workspaces/{a['id']}/rename", json={"path": "a.md", "new_path": "a.md"}
    )
    assert same.status_code == 200, same.text
    assert [x["path"] for x in client.get(url).json()] == ["a.md"]


def test_renaming_a_canvas_takes_its_state_along(client: TestClient) -> None:
    a, root = local_workspace(
        client, **{"sim.canvas.html": "<p/>", ".state__sim.json": "{}", ".state__busy.json": "{}"}
    )
    renamed = client.post(
        f"/api/workspaces/{a['id']}/rename",
        json={"path": "sim.canvas.html", "new_path": "kept.canvas.html"},
    )
    assert renamed.status_code == 200, renamed.text
    assert (root / ".state/kept.json").is_file() and not (root / ".state/sim.json").exists()
    clash = client.post(
        f"/api/workspaces/{a['id']}/rename",
        json={"path": "kept.canvas.html", "new_path": "busy.canvas.html"},
    )
    assert clash.status_code == 409 and (root / "kept.canvas.html").is_file()


def test_deleting_a_workspace_drops_its_redirects(client: TestClient) -> None:
    a, _ = local_workspace(client, **{"a.md": "a"})
    b, _ = local_workspace(client)
    _move(client, a, "a.md", b, "a.md")
    assert client.delete(f"/api/workspaces/{b['id']}").status_code == 204
    assert _resolve(client, a["slug"], "a.md") == {
        **_resolve(client, a["slug"], "a.md"),
        "status": "missing",
        "path": "a.md",
    }


def test_a_link_isnt_moved_and_attachments_match_however_spelled(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    a, a_root = local_workspace(client, **{"real.md": "r"})
    b, _ = local_workspace(client)
    (a_root / "link.md").symlink_to(a_root / "real.md")
    assert _move(client, a, "link.md", b, "link.md").status_code == 400
    assert (a_root / "real.md").is_file() and (a_root / "link.md").is_symlink()
    chat_id = client.post("/api/chats", json={"title": "Dot"}).json()["id"]
    url = f"/api/chats/{chat_id}/artifacts"
    client.post(url, json={"workspace_id": a["id"], "path": "./real.md"})
    monkeypatch.setattr(workspace_move, "running_turns", lambda: [("chat", chat_id)])
    assert _move(client, a, "real.md", b, "real.md").status_code == 409
    monkeypatch.setattr(workspace_move, "running_turns", lambda: [])
    assert _move(client, a, "real.md", b, "real.md").status_code == 200
    assert [(x["workspace_slug"], x["path"]) for x in client.get(url).json()] == [
        (b["slug"], "real.md")
    ]

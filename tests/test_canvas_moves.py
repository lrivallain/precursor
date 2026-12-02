"""Canvases moved to another workspace keep working from their conversation (#557)."""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from precursor.backend.config import get_settings
from precursor.backend.db import SessionLocal, init_db
from precursor.backend.main import create_app
from precursor.backend.models import CanvasFolderName, Chat
from precursor.backend.services import artifacts, canvases
from precursor.backend.services.mcp import precursor_server as ps
from tests.support import set_app_setting


@pytest.fixture(autouse=True)
async def _expose_canvas():
    await init_db()
    await set_app_setting("mcp_expose", {"canvas": True})
    yield
    await set_app_setting("mcp_expose", {})


async def _chat() -> Chat:
    async with SessionLocal() as session:
        chat = Chat(title="Moving chat", slug=f"moving-{uuid.uuid4().hex[:8]}")
        session.add(chat)
        await session.commit()
        await session.refresh(chat)
        return chat


def _workspace(client: TestClient) -> tuple[dict, Path]:
    resp = client.post(
        "/api/workspaces", json={"name": f"Keep {uuid.uuid4().hex[:6]}", "kind": "local"}
    )
    assert resp.status_code == 201, resp.text
    ws = resp.json()
    return ws, Path(get_settings().workspaces_dir) / ws["slug"]


def _move(client: TestClient, path: str, dst: dict, target: str) -> dict:
    canvas = client.get("/api/canvas/workspace").json()
    resp = client.post(
        f"/api/workspaces/{canvas['id']}/move",
        json={"path": path, "target_workspace_id": dst["id"], "target_path": target},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


async def test_a_moved_canvas_keeps_its_state_fence_and_tools() -> None:
    chat = await _chat()
    conv = chat.public_id
    canvases.write_canvas(conv, "sim", "html", "<p>one</p>")
    canvases.write_state(conv, "sim", {"n": 1})
    with TestClient(create_app()) as client:
        ws, root = _workspace(client)
        moved = _move(client, f"{conv}/sim.canvas.html", ws, "kept/sim.canvas.html")
        assert moved["moved"] == 2
        assert (root / "kept/.state/sim.json").is_file()
        assert not (canvases.canvas_root() / conv / ".state/sim.json").exists()
        # The fence in old messages still resolves, and so does its state.
        raw = client.get(f"/raw/canvas/{conv}/sim.canvas.html")
        assert raw.status_code == 200 and raw.text == "<p>one</p>"
        assert client.get(f"/api/canvas/{conv}/sim/state").json() == {"state": {"n": 1}}
        by_path = {"slug": ws["slug"], "path": "kept/sim.canvas.html"}
        assert client.get("/api/canvas/state", params=by_path).json() == {"state": {"n": 1}}
        put = client.put("/api/canvas/state", params=by_path, json={"state": {"n": 2}})
        assert put.status_code == 200
        assert client.get(f"/api/canvas/{conv}/sim/state").json() == {"state": {"n": 2}}
        assert (
            client.get("/api/canvas/state", params={"slug": ws["slug"], "path": "x.md"}).status_code
            == 400
        )

    # Now a workspace file: reading it takes the workspace read gate.
    gated = await ps.read_canvas(conversation_id=conv, name="sim")
    assert "workspaces" in gated["error"]
    await set_app_setting("mcp_expose", {"canvas": True, "workspaces": True})
    read = await ps.read_canvas(conversation_id=conv, name="sim")
    assert read["content"] == "<p>one</p>" and read["moved"] is True
    assert read["embed"] == f"```canvas\nws:{ws['slug']}/kept/sim.canvas.html\n```"
    # Writes go through the workspace tools (their gate, approval, definitions guard).
    edited = await ps.edit_canvas(
        conversation_id=conv, name="sim", edits=[{"find": "one", "replace": "two"}]
    )
    assert "write_workspace_file" in edited["error"] and edited["path"] == "kept/sim.canvas.html"
    rewritten = await ps.write_canvas(
        conversation_id=conv, name="sim", kind="html", content="<p>3</p>"
    )
    assert "write_workspace_file" in rewritten["error"]
    assert (root / "kept/sim.canvas.html").read_text(encoding="utf-8") == "<p>one</p>"
    assert not (canvases.canvas_root() / conv / "sim.canvas.html").exists()
    listing = await ps.list_canvases(conversation_id=conv)
    assert [c["path"] for c in listing["canvases"]] == ["kept/sim.canvas.html"]

    async with SessionLocal() as session:
        prompt = await artifacts.artifacts_prompt(session, "chat", chat.id)
    assert f"sim (html, embed path: ws:{ws['slug']}/kept/sim.canvas.html)" in prompt


async def test_deleting_the_conversation_keeps_moved_canvases() -> None:
    chat = await _chat()
    conv = chat.public_id
    canvases.write_canvas(conv, "flow", "mermaid", "graph TD; A-->B")
    with TestClient(create_app()) as client:
        ws, root = _workspace(client)
        _move(client, f"{conv}/flow.mmd", ws, "flow.mmd")
        assert client.delete(f"/api/chats/{chat.id}").status_code == 204
        assert (root / "flow.mmd").is_file()
        found = client.get(
            "/api/workspaces/resolve", params={"slug": "canvas", "path": f"{conv}/flow.mmd"}
        )
        assert found.json()["status"] == "missing"


async def test_a_whole_canvas_folder_moves_and_drops_its_display_name() -> None:
    chat = await _chat()
    conv = chat.public_id
    canvases.write_canvas(conv, "a", "svg", "<svg viewBox='0 0 1 1'></svg>")
    canvases.write_canvas(conv, "b", "mermaid", "graph TD; A-->B")
    with TestClient(create_app()) as client:
        client.put(f"/api/canvas/folders/{conv}/name", json={"name": "Network diagrams"})
        ws, root = _workspace(client)
        moved = _move(client, conv, ws, "Network diagrams")
        assert moved["node"]["type"] == "dir" and moved["moved"] == 2
        assert sorted(p.name for p in (root / "Network diagrams").iterdir()) == ["a.svg", "b.mmd"]
        assert not (canvases.canvas_root() / conv).exists()
    async with SessionLocal() as session:
        assert await session.get(CanvasFolderName, conv) is None
    listing = await ps.list_canvases(conversation_id=conv)
    assert sorted(c["name"] for c in listing["canvases"]) == ["a", "b"]


async def test_a_canvas_moved_under_another_suffix_takes_that_kind() -> None:
    chat = await _chat()
    conv = chat.public_id
    canvases.write_canvas(conv, "pic", "svg", "<svg viewBox='0 0 1 1'></svg>")
    with TestClient(create_app()) as client:
        ws, _ = _workspace(client)
        _move(client, f"{conv}/pic.svg", ws, "pic.mmd")
    listing = await ps.list_canvases(conversation_id=conv)
    assert [(c["name"], c["kind"]) for c in listing["canvases"]] == [("pic", "mermaid")]

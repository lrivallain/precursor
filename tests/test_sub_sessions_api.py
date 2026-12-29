"""MCP sub-sessions (#575): the local-only routes and the ``sessions`` MCP tools."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import UTC, datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete

from precursor.backend.db import SessionLocal, init_db
from precursor.backend.main import create_app
from precursor.backend.models import Chat, Message, MessageRole, SubSession
from precursor.backend.services import events
from precursor.backend.services.mcp.precursor_tools import _core
from precursor.backend.services.mcp.precursor_tools import sessions as tools
from precursor.backend.services.sub_sessions import runner
from precursor.backend.services.turn import TurnResult


async def _fake_turn(kind: str, container_id: int, prompt: str, **_kw: Any) -> TurnResult:
    column = "topic_id" if kind == "topic" else "chat_id"
    async with SessionLocal() as session:
        session.add(Message(**{column: container_id}, role=MessageRole.USER, content=prompt))
        session.add(
            Message(**{column: container_id}, role=MessageRole.ASSISTANT, content=f"re: {prompt}")
        )
        await session.commit()
    return TurnResult()


@pytest.fixture(autouse=True)
def _fake_turns(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr("precursor.backend.services.turn.run_container_turn", _fake_turn)

    async def working(_session: Any, _conv: Any) -> bool:
        return True  # a parent spawns from inside its own turn

    monkeypatch.setattr("precursor.backend.services.sub_sessions.spawn.is_working", working)
    runner.resume()
    yield
    # An app's lifespan ends by stopping the runner; the next test starts afresh.
    runner.resume()


@pytest.fixture
def client() -> Iterator[TestClient]:
    # A local caller: require_local wants a request addressed to localhost.
    with TestClient(create_app(), base_url="http://127.0.0.1") as c:
        yield c


def test_routes_spawn_read_and_list_children(client: TestClient) -> None:
    parent = client.post("/api/chats", json={"title": "Lead"}).json()["public_id"]
    sent = client.post(
        "/api/sessions",
        json={"kind": "chat", "prompt": "Find the bug", "parent_conversation_id": parent},
    )
    assert sent.status_code == 201, sent.text
    child = sent.json()
    assert child["kind"] == "chat" and child["depth"] == 1
    assert child["parent"]["conversation_id"] == parent
    assert child["url"].endswith(f"/chats/id/{child['conversation_id']}")

    children = client.get(f"/api/sessions/{parent}/children").json()
    assert [c["conversation_id"] for c in children] == [child["conversation_id"]]
    status = client.get(f"/api/sessions/{parent}").json()
    assert status["children"] == 1 and status["depth"] == 0

    missing = client.get("/api/sessions/not-a-conversation")
    assert missing.status_code == 404


def test_writes_and_message_reads_are_local_only() -> None:
    with TestClient(create_app(), base_url="http://phone.example") as remote:
        refused = remote.post("/api/sessions", json={"kind": "chat", "prompt": "x"})
        unread = remote.get("/api/sessions/any/messages")
    assert refused.status_code == 404
    assert unread.status_code == 404


def test_send_to_a_busy_child_is_a_conflict(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    chat = client.post("/api/chats", json={"title": "Busy"}).json()
    monkeypatch.setattr(events, "_live_streams", {("chat", chat["id"]): 1})
    busy = client.post(f"/api/sessions/{chat['public_id']}/send", json={"content": "hi"})
    assert busy.status_code == 409
    assert "busy" in busy.json()["detail"]


@pytest.fixture
def exposed(monkeypatch: pytest.MonkeyPatch) -> None:
    """The ``sessions`` section on, and the tools running inside the app process."""

    async def expose(_session: Any) -> dict[str, bool]:
        return {"sessions": True}

    monkeypatch.setattr(_core, "resolve_mcp_expose", expose)
    monkeypatch.setattr(events, "is_app_process", lambda: True)
    monkeypatch.setattr(tools, "_POLL_SECONDS", 0.01)


async def _chat(title: str) -> str:
    async with SessionLocal() as session:
        chat = Chat(title=title, slug=f"t-{datetime.now(UTC).timestamp()}")
        session.add(chat)
        await session.commit()
        return chat.public_id


async def test_tools_spawn_wait_and_read(exposed: None) -> None:
    await init_db()
    async with SessionLocal() as session:
        await session.execute(delete(SubSession))
        await session.commit()
    parent = await _chat("Lead")

    result = await tools.spawn_session(
        "chat", "Write the plan", parent_conversation_id=parent, wait=True
    )
    assert result["reply"] == "re: Write the plan", result
    child = result["conversation_id"]

    assert result["tree_turns_left"] == 29
    later = await tools.send_to_session(child, "And the tests?", wait=True)
    assert later["reply"] == "re: And the tests?"
    # Read again when the wait ends: the send spent one more.
    assert later["tree_turns_left"] == 28
    read = await tools.read_session(child, since_message_id=later["cursor"])
    assert [m["content"] for m in read["messages"]] == ["And the tests?", "re: And the tests?"]

    listed = await tools.list_sub_sessions(parent)
    assert listed["count"] == 1 and listed["sub_sessions"][0]["status"] == "idle"
    assert (await tools.get_session_status(child))["parent"]["conversation_id"] == parent
    await asyncio.gather(*runner._TASKS, return_exceptions=True)


async def test_tools_report_refusals_as_errors(exposed: None) -> None:
    assert "must not be empty" in (await tools.send_to_session(await _chat("x"), " "))["error"]
    missing = await tools.get_session_status("00000000-0000-0000-0000-000000000000")
    assert "No topic, chat or agent" in missing["error"]
    assert "parent_conversation_id" in (await tools.list_sub_sessions())["error"]
    crafted = "../workspaces/1/file?path=secret.txt"
    assert "not a conversation id" in (await tools.get_session_status(crafted))["error"]
    assert "not a conversation id" in (await tools.read_session(crafted))["error"]


async def test_tools_stay_off_until_exposed_even_for_agents(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PRECURSOR_MCP_FULL_ACCESS", "1")

    async def nothing(_session: Any) -> dict[str, bool]:
        return {}

    monkeypatch.setattr(_core, "resolve_mcp_expose", nothing)
    result = await tools.spawn_session("chat", "x")
    assert "not exposed" in result["error"]


def test_a_remote_device_starts_a_chat_but_cannot_spawn_a_session(client: TestClient) -> None:
    # The quick prompt bar through a satellite's local UI reaches the gateway
    # as a remote, paired device (ADR-0003): /api/sessions stays local-only.
    remote = {"X-Forwarded-For": "203.0.113.5", "X-Client-Id": "quick"}
    started = client.post("/api/chats/start", json={"prompt": "Plan my week"}, headers=remote)
    assert started.status_code == 201, started.text
    chat = started.json()
    assert chat["kind"] == "chat"
    assert chat["url"].endswith(f"/chats/id/{chat['conversation_id']}")
    spawned = client.post("/api/sessions", json={"kind": "chat", "prompt": "x"}, headers=remote)
    assert spawned.status_code == 404

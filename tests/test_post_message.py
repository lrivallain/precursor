"""The MCP ``post_message`` tool takes its topic's turn, in the app (#587)."""

from __future__ import annotations

import asyncio
import contextvars
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from precursor.backend.main import create_app
from precursor.backend.services import events as ev
from precursor.backend.services import turn_lifecycle
from precursor.backend.services.mcp.precursor_tools import _app
from precursor.backend.services.mcp.precursor_tools.actions import post_message
from precursor.backend.services.turn import TurnResult
from tests.test_turn_starters import KIND, _held_elsewhere, _topic


@pytest.fixture(autouse=True)
def _in_the_app(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setenv("PRECURSOR_MCP_FULL_ACCESS", "1")
    original = ev.is_app_process()
    ev._is_app_process = True
    yield
    ev._is_app_process = original


def _turns(monkeypatch: pytest.MonkeyPatch, *, gate: asyncio.Event | None = None) -> list[str]:
    """Fake turns replying "Done." as message 42: the prompts they ran."""
    ran: list[str] = []

    async def turn(_kind: str, _id: int, prompt: str, **_kw: Any) -> TurnResult:
        ran.append(prompt)
        if gate is not None:
            await gate.wait()
        return TurnResult(user_message_id=41, reply="Done.", reply_message_id=42)

    monkeypatch.setattr("precursor.backend.services.turn.run_container_turn", turn)
    return ran


async def test_the_reply_is_the_turns_own(monkeypatch: pytest.MonkeyPatch) -> None:
    topic_id = await _topic()
    ran = _turns(monkeypatch)
    out = await post_message(topic_id, "Summarise")
    assert ran == ["Summarise"]
    assert (out["reply"], out["message_id"]) == ("Done.", 42)
    assert out["topic"]["title"] == "Starter"


async def test_a_busy_topic_answers_busy_and_posts_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topic_id = await _topic()
    ran = _turns(monkeypatch)
    async with _held_elsewhere(topic_id):
        out = await post_message(topic_id, "Summarise")
    assert "already running" in out["error"]
    assert ran == []


async def test_stop_stops_the_posted_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    topic_id = await _topic()
    ran = _turns(monkeypatch, gate=asyncio.Event())
    post = asyncio.create_task(post_message(topic_id, "Summarise"))
    while not ran:
        await asyncio.sleep(0)
    assert await turn_lifecycle.cancel_running_turns(KIND, topic_id)
    out = await asyncio.wait_for(post, 5)
    assert "stopped" in out["error"]
    assert not turn_lifecycle.is_busy(KIND, topic_id)


async def test_a_turn_past_the_timeout_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    topic_id = await _topic()
    _turns(monkeypatch, gate=asyncio.Event())

    async def short(_session: Any) -> float:
        return 0.2

    monkeypatch.setattr(
        "precursor.backend.routers.chat.resolve_scheduled_run_timeout_seconds", short
    )
    out = await post_message(topic_id, "Summarise")
    assert "timed out" in out["error"]
    assert not turn_lifecycle.is_busy(KIND, topic_id)


async def test_a_parked_turn_says_it_waits_for_an_approval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topic_id = await _topic()

    async def parked(*_a: Any, **_kw: Any) -> TurnResult:
        return TurnResult(user_message_id=41, awaiting_approval=True)

    monkeypatch.setattr("precursor.backend.services.turn.run_container_turn", parked)
    out = await post_message(topic_id, "Publish it")
    assert out["reply"] is None
    assert "approval" in out["note"]


async def test_a_stdio_server_runs_the_turn_in_the_app(monkeypatch: pytest.MonkeyPatch) -> None:
    topic_id = await _topic()
    ev._is_app_process = False

    async def run_timeout(_session: Any) -> int:
        return 50

    monkeypatch.setattr(
        "precursor.backend.services.mcp.precursor_tools.actions."
        "resolve_scheduled_run_timeout_seconds",
        run_timeout,
    )
    calls: list[tuple[str, str, Any, float]] = []

    async def app(method: str, path: str, payload: Any, *, timeout: float) -> _app.AppResult:
        calls.append((method, path, payload, timeout))
        return {"reply": "Done.", "message_id": 42, "awaiting_approval": False}, None

    monkeypatch.setattr(_app, "app_call", app)
    out = await post_message(topic_id, "Summarise")
    assert out["reply"] == "Done."
    [(method, path, payload, timeout)] = calls
    assert (method, path, payload) == (
        "POST",
        f"/api/topics/{topic_id}/messages/headless",
        {"content": "Summarise"},
    )
    assert timeout > 50  # beyond the turn's own timeout, which answers first


def test_the_route_is_local_and_refuses_a_busy_topic(monkeypatch: pytest.MonkeyPatch) -> None:
    ran = _turns(monkeypatch)
    with TestClient(create_app(), base_url="http://127.0.0.1") as client:
        topic_id = client.post("/api/topics", json={"title": "Posted"}).json()["id"]
        path = f"/api/topics/{topic_id}/messages/headless"
        # Held from another context: the client's requests copy this one's, and a
        # reservation in it would be the request's own, taken over by its turn.
        elsewhere, hold = contextvars.Context(), turn_lifecycle.reserved(KIND, topic_id)
        elsewhere.run(hold.__enter__)
        busy = client.post(path, json={"content": "Hi"})
        elsewhere.run(hold.__exit__, None, None, None)
        assert busy.status_code == 409, busy.text
        done = client.post(path, json={"content": "Hi"})
        assert done.json() == {"reply": "Done.", "message_id": 42, "awaiting_approval": False}
    with TestClient(create_app(), base_url="http://example.com") as remote:
        assert remote.post(path, json={"content": "Hi"}).status_code in (403, 404)
    assert ran == ["Hi"]


async def test_a_failed_turn_reports_its_error(monkeypatch: pytest.MonkeyPatch) -> None:
    topic_id = await _topic()

    async def failing(*_a: Any, **_kw: Any) -> TurnResult:
        raise RuntimeError("model unavailable")

    monkeypatch.setattr("precursor.backend.services.turn.run_container_turn", failing)
    out = await post_message(topic_id, "Summarise")
    assert out["error"] == "The assistant turn failed: model unavailable"
    assert not turn_lifecycle.is_busy(KIND, topic_id)


async def test_overlong_content_is_an_error_not_a_crash() -> None:
    topic_id = await _topic()
    out = await post_message(topic_id, "x" * 100_001)
    assert "not valid" in out["error"]

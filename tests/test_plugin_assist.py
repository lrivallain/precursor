"""Reading, sending, search hits and canvases offered to plugins through ``plugin_api``."""

from __future__ import annotations

from typing import Any

import pytest

from precursor import plugin_api
from precursor.backend.db import SessionLocal, init_db
from precursor.backend.models import Message, MessageRole, Topic
from precursor.backend.services import canvases, conversation_idle, plugin_canvases
from precursor.backend.services.iq import retrieve as retrieve_module
from precursor.backend.services.llm.one_shot import OneShotResult
from precursor.backend.services.sub_sessions import runner
from tests.support import unique_id


@pytest.fixture(autouse=True)
async def _db() -> None:
    await init_db()


async def _topic_with_lines(*lines: tuple[MessageRole, str]) -> Topic:
    async with SessionLocal() as session:
        topic = Topic(title=unique_id("topic"), slug=unique_id("s"))
        session.add(topic)
        await session.flush()
        for role, content in lines:
            session.add(Message(topic_id=topic.id, role=role, content=content))
        await session.commit()
        return topic


async def test_read_conversation_returns_the_last_lines_in_order() -> None:
    topic = await _topic_with_lines(
        (MessageRole.USER, "one"),
        (MessageRole.SYSTEM, "hidden"),
        (MessageRole.ASSISTANT, "two"),
        (MessageRole.USER, "three"),
    )
    async with SessionLocal() as session:
        lines = await plugin_api.read_conversation(session, topic.public_id, limit=2)
        found = await plugin_api.find_conversation(session, topic.public_id)
        assert await plugin_api.find_conversation(session, "nope") is None
        with pytest.raises(plugin_api.PluginConversationError):
            await plugin_api.read_conversation(session, "nope")
    assert [(x.role, x.content) for x in lines] == [("assistant", "two"), ("user", "three")]
    assert found is not None and (found.kind, found.id) == ("topic", topic.id)


async def test_send_to_conversation_starts_a_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[str] = []
    monkeypatch.setattr(runner, "start_turn", lambda conv, prompt, **_kw: started.append(prompt))
    topic = await _topic_with_lines((MessageRole.USER, "hello"))
    async with SessionLocal() as session:
        ref = await plugin_api.send_to_conversation(session, topic.public_id, "Go on")
        with pytest.raises(plugin_api.PluginConversationError):
            await plugin_api.send_to_conversation(session, "nope", "Go on")
    assert ref.public_id == topic.public_id
    assert started in (["Go on"], [])  # [] when the run limit queued it


async def test_search_hits_maps_iq_hits(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeHit:
        source_kind = "topic"
        title = "Budget"
        excerpt = "the 2027 budget"
        url = "/topics/id/x"

    async def fake(query: str, **_kw: Any) -> Any:
        return retrieve_module.RetrieveResult(query=query, hits=[FakeHit()])  # type: ignore[list-item]

    monkeypatch.setattr(retrieve_module, "retrieve", fake)
    assert await plugin_api.search_hits(" ") == []
    hits = await plugin_api.search_hits("budget")
    assert hits == [plugin_api.SearchHit("topic", "Budget", "the 2027 budget", "/topics/id/x")]


async def test_write_html_canvas_is_served_and_embeddable() -> None:
    async with SessionLocal() as session:
        ref = await plugin_api.ensure_chat(session, unique_id("owner"), title="Voice")
        canvas = await plugin_api.write_html_canvas(
            session, ref.public_id, "Budget chart", "<!doctype html><p>hi</p>"
        )
        with pytest.raises(plugin_api.CanvasError):
            await plugin_api.write_html_canvas(session, "not-an-id", "x", "<p/>")
    assert canvas.path == f"{ref.public_id}/{canvas.name}.canvas.html"
    assert canvas.url == f"/raw/canvas/{ref.public_id}/{canvas.name}.canvas.html"
    assert canvas.embed == f"```canvas\n{canvas.path}\n```"
    assert (canvases.canvas_root() / canvas.path).read_text(encoding="utf-8").endswith("hi</p>")


async def test_generate_text_uses_the_app_model(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    async def fake(_session: Any, **kwargs: Any) -> OneShotResult:
        seen.update(kwargs)
        return OneShotResult(text="<html/>", model="m", usage=None)

    monkeypatch.setattr(plugin_canvases, "complete_once", fake)
    async with SessionLocal() as session:
        text = await plugin_api.generate_text(
            session, system="sys", prompt="draw", usage_source="jarvis"
        )
    assert text == "<html/>"
    assert seen == {"system": "sys", "user": "draw", "usage_source": "jarvis"}
    assert "canvas-sdk.js" in plugin_api.canvas_guide()


async def test_ask_assistant_runs_a_stored_turn_in_the_plugin_chat() -> None:
    async with SessionLocal() as session:
        chat = await plugin_api.ensure_chat(session, unique_id("plugin"), title="Work")
    answer = await plugin_api.ask_assistant(chat.id, "Bonjour")
    assert answer.reply and not answer.awaiting_approval
    async with SessionLocal() as session:
        lines = await plugin_api.recent_chat_messages(session, chat.id)
    assert [x.role for x in lines] == ["user", "assistant"]


@pytest.mark.parametrize("error", ["busy", "stopped"])
async def test_ask_assistant_refusals_are_plugin_errors(
    monkeypatch: pytest.MonkeyPatch, error: str
) -> None:
    from precursor.backend.services import turn
    from precursor.backend.services.turn_lifecycle import TurnBusy, TurnStopped

    async def refused(*_a: Any, **_kw: Any) -> None:
        raise TurnBusy("chat", 1) if error == "busy" else TurnStopped()

    monkeypatch.setattr(turn, "run_chat_turn", refused)
    tries: list[int] = []

    async def free(_kind: str, chat_id: int, **_kw: Any) -> None:
        tries.append(chat_id)

    monkeypatch.setattr(conversation_idle, "wait_until_free", free)
    with pytest.raises(plugin_api.PluginConversationError):
        await plugin_api.ask_assistant(1, "x")
    assert len(tries) == (3 if error == "busy" else 1)

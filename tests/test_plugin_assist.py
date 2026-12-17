"""Reading, sending, search hits and canvases offered to plugins through ``plugin_api``."""

from __future__ import annotations

import asyncio
import json
import uuid
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import select

from precursor import plugin_api
from precursor.backend.db import SessionLocal, init_db
from precursor.backend.models import AgentEventRecord, AgentSession, Message, MessageRole, Topic
from precursor.backend.services import (
    canvas_moves,
    canvases,
    conversation_idle,
    plugin_canvases,
    turn_lifecycle,
)
from precursor.backend.services.conversation_turn import load_model_history
from precursor.backend.services.iq import retrieve as retrieve_module
from precursor.backend.services.llm.one_shot import OneShotResult
from precursor.backend.services.sub_sessions import common as sub_session_common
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
    assert started == ["Go on"]


async def _busy_chat(seconds: float) -> tuple[Any, asyncio.Task[None]]:
    """A plugin chat with a turn reserved for ``seconds`` by a task of its own
    (a reservation is released in the context that took it)."""
    async with SessionLocal() as session:
        chat = await plugin_api.ensure_chat(session, unique_id("owner"), title="Busy")
    held = asyncio.Event()

    async def hold() -> None:
        with turn_lifecycle.reserved("chat", chat.id):
            held.set()
            await asyncio.sleep(seconds)

    task = asyncio.create_task(hold())
    await held.wait()
    return chat, task


async def _release(task: asyncio.Task[None]) -> None:
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def test_send_to_conversation_waits_for_a_busy_chat(monkeypatch: pytest.MonkeyPatch) -> None:
    started: list[str] = []
    monkeypatch.setattr(runner, "start_turn", lambda conv, prompt, **_kw: started.append(prompt))
    chat, holding = await _busy_chat(0.3)
    async with SessionLocal() as session:
        await plugin_api.send_to_conversation(session, chat.public_id, "Go on", wait=10)
    await holding
    assert started == ["Go on"]


async def test_send_to_conversation_gives_up_on_a_chat_still_busy() -> None:
    chat, holding = await _busy_chat(30)
    try:
        async with SessionLocal() as session:
            with pytest.raises(plugin_api.PluginConversationError, match="still busy"):
                await plugin_api.send_to_conversation(session, chat.public_id, "Go on", wait=0.2)
    finally:
        await _release(holding)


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


async def test_write_html_canvas_refuses_an_unknown_conversation_or_a_moved_canvas(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with SessionLocal() as session:
        with pytest.raises(plugin_api.CanvasError, match="No conversation"):
            await plugin_api.write_html_canvas(session, str(uuid.uuid4()), "x", "<p/>")
        ref = await plugin_api.ensure_chat(session, unique_id("owner"), title="Voice")

        async def moved(_session: Any, _conv: str, name: str) -> Any:
            return SimpleNamespace(
                name=name, workspace=SimpleNamespace(slug="notes"), path="a.html"
            )

        monkeypatch.setattr(canvas_moves, "locate", moved)
        with pytest.raises(plugin_api.CanvasError, match="moved"):
            await plugin_api.write_html_canvas(session, ref.public_id, "chart", "<p/>")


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


async def test_ask_assistant_stores_the_prompt_with_the_plugin_kind() -> None:
    async with SessionLocal() as session:
        chat = await plugin_api.ensure_chat(session, unique_id("plugin"), title="Work")
    answer = await plugin_api.ask_assistant(chat.id, "Mes réunions ?", kind="jarvis.delegated")
    assert answer.reply
    async with SessionLocal() as session:
        rows = (
            await session.scalars(
                select(Message).where(Message.chat_id == chat.id).order_by(Message.id)
            )
        ).all()
        history = await load_model_history(session, "chat", chat.id)
    assert [(m.role, m.kind) for m in rows] == [
        (MessageRole.USER, "jarvis.delegated"),
        (MessageRole.ASSISTANT, None),
    ]
    # The model reads it as the user's turn, by its role.
    assert (history[0].role, history[0].content) == ("user", "Mes réunions ?")


@pytest.mark.parametrize("kind", ["delegated", "Jarvis.Delegated", "j." + "x" * 40])
async def test_ask_assistant_refuses_a_bad_kind_before_any_turn(
    monkeypatch: pytest.MonkeyPatch, kind: str
) -> None:
    from precursor.backend.services import turn

    async def no_turn(*_a: Any, **_kw: Any) -> None:
        raise AssertionError("no turn should run")

    monkeypatch.setattr(turn, "run_chat_turn", no_turn)
    with pytest.raises(plugin_api.PluginConversationError, match="namespaced"):
        await plugin_api.ask_assistant(1, "x", kind=kind)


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

    async def free(_kind: str, chat_id: int, **_kw: Any) -> bool:
        tries.append(chat_id)
        return False

    monkeypatch.setattr(conversation_idle, "busy", free)
    # A chat of its own: one this test didn't make may not exist when it runs alone.
    async with SessionLocal() as session:
        chat = await plugin_api.ensure_chat(session, unique_id("plugin"), title="Refused")
    with pytest.raises(plugin_api.PluginConversationError):
        await plugin_api.ask_assistant(chat.id, "x")
    assert len(tries) == (3 if error == "busy" else 1)


async def test_ask_assistant_waits_for_the_turn_running_in_the_chat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from precursor.backend.services import turn

    seen_busy: list[bool] = []

    async def fake_turn(chat_id: int, _prompt: str, **_kw: Any) -> Any:
        seen_busy.append(turn_lifecycle.is_busy("chat", chat_id))
        return SimpleNamespace(user_message_id=1, reply="ok", awaiting_approval=False)

    monkeypatch.setattr(turn, "run_chat_turn", fake_turn)
    chat, holding = await _busy_chat(0.3)
    answer = await plugin_api.ask_assistant(chat.id, "x", wait=10)
    await holding
    assert answer.reply == "ok"
    assert seen_busy == [False]


async def test_ask_assistant_times_the_turn_apart_from_the_wait(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from precursor.backend.services import turn

    async def slow_turn(_chat_id: int, _prompt: str, **_kw: Any) -> Any:
        await asyncio.sleep(5)

    monkeypatch.setattr(turn, "run_chat_turn", slow_turn)
    chat, holding = await _busy_chat(30)
    try:
        with pytest.raises(plugin_api.PluginConversationError, match="still answering"):
            await plugin_api.ask_assistant(chat.id, "x", wait=0.2)
    finally:
        await _release(holding)
    with pytest.raises(plugin_api.PluginConversationError, match="No answer in time"):
        await plugin_api.ask_assistant(chat.id, "x", timeout=0.2)


async def test_read_conversation_of_an_agent_returns_its_newest_lines(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sub_session_common, "_LATEST_BATCH", 3)
    async with SessionLocal() as session:
        agent = AgentSession(title=unique_id("agent"), task_prompt="x", status="completed")
        session.add(agent)
        await session.flush()
        for i in range(10):
            kind = "user_message" if i % 2 == 0 else "assistant_message"
            text = json.dumps({"kind": kind, "text": f"line {i}"})
            session.add(AgentEventRecord(agent_session_id=agent.id, payload=text))
            session.add(AgentEventRecord(agent_session_id=agent.id, payload='{"kind":"tool"}'))
        await session.commit()
        lines = await plugin_api.read_conversation(session, agent.public_id, limit=3)
    assert [(x.role, x.content) for x in lines] == [
        ("assistant", "line 7"),
        ("user", "line 8"),
        ("assistant", "line 9"),
    ]

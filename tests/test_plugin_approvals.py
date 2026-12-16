"""A plugin's chat parked on an approval: listed, answered and resumed through ``plugin_api``."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from sqlalchemy import select

from precursor import plugin_api
from precursor.backend.db import SessionLocal
from precursor.backend.models import Chat, Message, MessageRole
from precursor.backend.services import plugin_approvals, turn_lifecycle
from precursor.backend.services.events import get_bus, set_current_client_id
from precursor.backend.services.llm.base import ProviderEvent, ToolCallsEvent, TurnDoneEvent
from tests import test_topic_turn as fakes
from tests.support import unique_id
from tests.test_topic_turn import enabled_servers  # noqa: F401
from tests.test_unattended_approvals import _WRITE, _publish_round

pytestmark = pytest.mark.usefixtures("enabled_servers")

_INTENT = json.dumps(
    {"action": "Add the status: accepted label to issue 652", "reason": "Triage", "risk": "low"}
)


def _intents(*ids: str, arguments: str = _INTENT) -> list[ProviderEvent]:
    calls = [fakes._Call(i, "request_approval", arguments) for i in ids]
    return [ToolCallsEvent(calls=calls), TurnDoneEvent(finish_reason="tool_calls")]  # type: ignore[arg-type]


async def _parked(
    monkeypatch: pytest.MonkeyPatch,
    provider: fakes._ScriptedProvider,
    *,
    policy: str = "balanced",
    **mcp: Any,
) -> tuple[str, int]:
    """A new chat of a new plugin whose first turn (``provider``'s) parked.

    The policy is the chat's own, never the global default another test may
    have left (``manual`` doesn't offer ``request_approval``)."""
    fakes._install_provider(monkeypatch, provider)
    fakes._install_mcp(monkeypatch, **mcp)
    owner = unique_id("plugin")
    async with SessionLocal() as session:
        ref = await plugin_api.create_chat(session, owner, title="Voice")
        chat = await session.get(Chat, ref.id)
        assert chat is not None
        chat.approval_policy = policy
        await session.commit()
    assert (await plugin_api.ask_assistant(ref.id, "Go")).awaiting_approval
    return owner, ref.id


async def _pending(owner: str, chat_id: int) -> list[plugin_api.PendingApproval]:
    async with SessionLocal() as session:
        return await plugin_api.pending_approvals(session, owner, chat_id)


async def _decide(owner: str, chat_id: int, approval_id: int, **kwargs: Any) -> int:
    async with SessionLocal() as session:
        return await plugin_api.decide_approval(session, owner, chat_id, approval_id, **kwargs)


async def _tool_rows(chat_id: int) -> list[str]:
    async with SessionLocal() as session:
        found = await session.execute(
            select(Message.content)
            .where(Message.chat_id == chat_id, Message.role == MessageRole.TOOL)
            .order_by(Message.id)
        )
        return list(found.scalars())


async def test_an_intent_is_read_approved_and_resumed(monkeypatch: pytest.MonkeyPatch) -> None:
    provider = fakes._ScriptedProvider(_intents("i1"), fakes._answer("Label added."))
    owner, chat_id = await _parked(monkeypatch, provider)

    (waiting,) = await _pending(owner, chat_id)
    assert (waiting.kind, waiting.tool_name, waiting.server) == ("intent", "request_approval", "")
    assert waiting.action == "Add the status: accepted label to issue 652"
    assert (waiting.reason, waiting.risk, waiting.arguments) == ("Triage", "low", _INTENT)

    assert await _decide(owner, chat_id, waiting.id, approve=True) == 0
    assert await _pending(owner, chat_id) == []

    heard: list[str] = []

    async def on_text(text: str) -> None:
        heard.append(text)

    answer = await plugin_api.resume_assistant(owner, chat_id, on_text=on_text)
    assert answer == plugin_api.AssistantAnswer("Label added.", False)
    assert "".join(heard) == "Label added."
    (tool_row,) = await _tool_rows(chat_id)
    assert "approved" in tool_row.lower()
    with pytest.raises(plugin_api.PluginConversationError, match="Nothing to resume"):
        await plugin_api.resume_assistant(owner, chat_id)


async def test_a_denied_tool_call_is_not_run_and_the_model_hears_why(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    ran: list[str] = []

    async def run(_server: str, raw_name: str, _args: dict[str, Any]) -> Any:
        ran.append(raw_name)

    provider = fakes._ScriptedProvider(_publish_round(), fakes._answer("Left as is."))
    owner, chat_id = await _parked(
        monkeypatch, provider, policy="manual", tools=[_WRITE], handler=run
    )

    (waiting,) = await _pending(owner, chat_id)
    assert (waiting.kind, waiting.server, waiting.action, waiting.risk) == (
        "tool",
        "acme",
        None,
        None,
    )
    await _decide(owner, chat_id, waiting.id, approve=False, feedback="Not today")
    with pytest.raises(plugin_api.PluginConversationError, match="already answered"):
        await _decide(owner, chat_id, waiting.id, approve=True)

    answer = await plugin_api.resume_assistant(owner, chat_id)
    assert answer.reply == "Left as is." and not answer.awaiting_approval
    assert ran == []
    (tool_row,) = await _tool_rows(chat_id)
    assert "denied" in tool_row and "Not today" in tool_row


async def test_resume_is_refused_while_a_call_still_waits_or_a_turn_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = fakes._ScriptedProvider(_intents("i1", "i2"), fakes._answer("Done."))
    owner, chat_id = await _parked(monkeypatch, provider)

    first, second = await _pending(owner, chat_id)
    assert await _decide(owner, chat_id, first.id, approve=True) == 1
    with pytest.raises(plugin_api.PluginConversationError, match="still need an answer"):
        await plugin_api.resume_assistant(owner, chat_id)

    await _decide(owner, chat_id, second.id, approve=True)
    held = asyncio.Event()

    async def hold() -> None:
        with turn_lifecycle.reserved("chat", chat_id):
            held.set()
            await asyncio.sleep(30)

    holding = asyncio.create_task(hold())
    await held.wait()
    try:
        with pytest.raises(plugin_api.PluginConversationError, match="already answering"):
            await plugin_api.resume_assistant(owner, chat_id)
    finally:
        holding.cancel()
        await asyncio.gather(holding, return_exceptions=True)
    assert (await plugin_api.resume_assistant(owner, chat_id)).reply == "Done."


class _SlowResume(fakes._ScriptedProvider):
    """Parks on an intent, then never finishes the resumed round."""

    async def stream_chat_with_tools(self, **kwargs: Any) -> Any:
        if self.calls:
            await asyncio.sleep(30)
        async for event in super().stream_chat_with_tools(**kwargs):
            yield event


async def test_a_resume_past_its_timeout_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    owner, chat_id = await _parked(monkeypatch, _SlowResume(_intents("i1")))
    (waiting,) = await _pending(owner, chat_id)
    await _decide(owner, chat_id, waiting.id, approve=True)

    with pytest.raises(plugin_api.PluginConversationError, match="No answer in time"):
        await plugin_api.resume_assistant(owner, chat_id, timeout=0.5)
    assert not turn_lifecycle.is_busy("chat", chat_id)


async def test_another_plugins_chat_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    owner, chat_id = await _parked(monkeypatch, fakes._ScriptedProvider(_intents("i1")))
    (waiting,) = await _pending(owner, chat_id)

    stranger = unique_id("other")
    async with SessionLocal() as session:
        ensured = await plugin_api.ensure_chat(session, stranger, title="Its own")
        assert await plugin_api.pending_approvals(session, stranger, ensured.id) == []
        with pytest.raises(plugin_api.PluginConversationError, match="not one of"):
            await plugin_api.pending_approvals(session, stranger, chat_id)
        with pytest.raises(plugin_api.PluginConversationError, match="not one of"):
            await plugin_api.decide_approval(session, stranger, chat_id, waiting.id, approve=True)
        with pytest.raises(plugin_api.PluginConversationError, match="No such approval"):
            await plugin_api.decide_approval(
                session, stranger, ensured.id, waiting.id, approve=True
            )
    with pytest.raises(plugin_api.PluginConversationError, match="not one of"):
        await plugin_api.resume_assistant(stranger, chat_id)
    assert [p.id for p in await _pending(owner, chat_id)] == [waiting.id]


async def test_a_decision_tells_open_views(monkeypatch: pytest.MonkeyPatch) -> None:
    owner, chat_id = await _parked(monkeypatch, fakes._ScriptedProvider(_intents("i1")))
    (waiting,) = await _pending(owner, chat_id)

    # Decided from a plugin route the page called: that window must hear it too.
    set_current_client_id("window-1")
    try:
        async with get_bus().subscribe() as queue:
            await _decide(owner, chat_id, waiting.id, approve=True)
            events = [queue.get_nowait() for _ in range(queue.qsize())]
    finally:
        set_current_client_id(None)
    assert {"type": "approval.changed", "chat_id": chat_id, "client_id": None} in [
        {"type": e["type"], "chat_id": e.get("chat_id"), "client_id": e.get("client_id")}
        for e in events
    ]


async def _resuming(owner: str, chat_id: int) -> asyncio.Task[plugin_api.AssistantAnswer]:
    """A resume started in a task of its own, its turn running."""
    task = asyncio.create_task(plugin_api.resume_assistant(owner, chat_id))
    async with asyncio.timeout(5):
        while ("chat", chat_id) not in turn_lifecycle.running_turns():
            assert not task.done(), task.result()
            await asyncio.sleep(0.02)
    await asyncio.sleep(0.2)  # into the provider's slow round
    return task


async def test_a_stop_from_the_page_ends_the_resume(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, chat_id = await _parked(monkeypatch, _SlowResume(_intents("i1", "i2")))
    first, second = await _pending(owner, chat_id)
    await _decide(owner, chat_id, first.id, approve=True)
    await _decide(owner, chat_id, second.id, approve=True)

    resuming = await _resuming(owner, chat_id)
    assert await turn_lifecycle.cancel_running_turns("chat", chat_id)
    with pytest.raises(plugin_api.PluginConversationError, match="was stopped"):
        await resuming
    assert not turn_lifecycle.is_busy("chat", chat_id)


async def test_cancelling_the_caller_stops_the_resumed_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, chat_id = await _parked(monkeypatch, _SlowResume(_intents("i1")))
    (waiting,) = await _pending(owner, chat_id)
    await _decide(owner, chat_id, waiting.id, approve=True)

    resuming = await _resuming(owner, chat_id)
    resuming.cancel()
    with pytest.raises(asyncio.CancelledError):
        await resuming
    assert not turn_lifecycle.is_busy("chat", chat_id)


async def test_a_resume_can_park_again_with_only_the_servers_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = fakes._ScriptedProvider(_intents("i1"), _intents("i2"), fakes._answer("Done."))
    owner, chat_id = await _parked(monkeypatch, provider)
    (first,) = await _pending(owner, chat_id)
    await _decide(owner, chat_id, first.id, approve=True)
    acquired = fakes._install_mcp(monkeypatch)

    answer = await plugin_api.resume_assistant(owner, chat_id, servers={"fetch"})
    assert answer.awaiting_approval and answer.reply == ""
    assert [p.id for p in await _pending(owner, chat_id)] != [first.id]
    assert acquired and all(names == ["fetch"] for names in acquired)
    with pytest.raises(plugin_api.PluginConversationError, match="collection"):
        await plugin_api.resume_assistant(owner, chat_id, servers="fetch")


async def test_a_malformed_intent_is_still_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    arguments = json.dumps({"action": "  ", "reason": 3, "risk": ["high"]})
    provider = fakes._ScriptedProvider(_intents("i1", arguments=arguments))
    owner, chat_id = await _parked(monkeypatch, provider)
    (waiting,) = await _pending(owner, chat_id)
    assert (waiting.action, waiting.reason, waiting.risk) == (None, None, None)


async def test_a_sign_in_needed_during_a_resume_raises_the_banner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    raised: list[tuple[str, str]] = []

    async def banner(server: str, message: str, **_kw: Any) -> None:
        raised.append((server, message))

    monkeypatch.setattr(plugin_approvals, "publish_mcp_auth_required", banner)
    heard = plugin_approvals._Heard(None)
    data = json.dumps({"server": "acme", "message": "Sign in", "tool": "publish"})
    await heard.take({"event": "mcp_auth_required", "data": data})
    assert raised == [("acme", "Sign in")]


async def test_a_turn_stopped_before_its_first_step_still_ends_its_relay() -> None:
    chat_id = 10**9  # no row needed: the turn never runs

    async def never() -> Any:
        yield {"event": "delta", "data": "{}"}

    relay = turn_lifecycle.lifecycle_stream("chat", chat_id, never())
    assert await turn_lifecycle.cancel_running_turns("chat", chat_id)
    async with asyncio.timeout(5):
        assert [e["event"] async for e in relay] == ["turn"]
    assert not turn_lifecycle.is_busy("chat", chat_id)


async def test_an_error_after_a_reply_is_still_a_failure() -> None:
    finished = asyncio.get_running_loop().create_future()
    finished.set_result(None)
    task = asyncio.ensure_future(finished)
    await task
    heard = plugin_approvals._Heard(None)
    await heard.take({"event": "done", "data": json.dumps({"content": "First answer"})})
    await heard.take({"event": "error", "data": json.dumps({"message": "Provider down"})})
    with pytest.raises(plugin_api.PluginConversationError, match="Provider down"):
        plugin_approvals._outcome(task, heard)  # type: ignore[arg-type]

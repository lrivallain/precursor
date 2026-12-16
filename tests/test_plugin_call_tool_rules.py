"""``plugin_api.call_tool`` follows the approval rules of the topic or chat it
is made for (#661), not those of some chat of the plugin's own."""

from __future__ import annotations

import dataclasses
from types import SimpleNamespace
from typing import Any

import pytest

from precursor import plugin_api
from precursor.backend.db import SessionLocal, init_db
from precursor.backend.models import Chat, Topic
from precursor.backend.models.approval_rule import RULE_ALLOW, RULE_ASK
from precursor.backend.services import approval_rules, plugin_tools
from tests.support import unique_id
from tests.test_plugin_voice_api import _manager

Called = list[tuple[str, str, dict[str, Any]]]


@pytest.fixture(autouse=True)
async def _db() -> None:
    await init_db()


@pytest.fixture
def workiq(monkeypatch: pytest.MonkeyPatch) -> Called:
    """An enabled ``workiq`` server whose ``fetch`` is read-only; the real
    approval gate decides (no policy forced)."""
    called: Called = []
    ok = SimpleNamespace(content=[SimpleNamespace(text="9 réunions")], is_error=False)
    monkeypatch.setattr(plugin_tools, "get_mcp_client_manager", lambda: _manager(ok, called))

    async def enabled(_session: Any) -> dict[str, bool]:
        return {"workiq": True}

    monkeypatch.setattr(plugin_tools, "resolve_mcp_enabled", enabled)
    return called


async def _topic(policy: str, rule: str | None = None) -> plugin_api.ConversationRef:
    async with SessionLocal() as session:
        topic = Topic(title=unique_id("Voice topic "), slug=unique_id("voice-"))
        topic.approval_policy = policy
        session.add(topic)
        await session.commit()
        if rule is not None:
            await approval_rules.create_rule(
                session,
                effect=rule,
                server="workiq",
                tool="fetch",
                scope="topic",
                topic_id=topic.id,
            )
        ref = await plugin_api.find_conversation(session, topic.public_id)
    assert ref is not None and ref.kind == "topic"
    return ref


async def _plugin_chat(policy: str, rule: str | None = None) -> plugin_api.ConversationRef:
    """A chat of the plugin's own, with its own policy and rule."""
    async with SessionLocal() as session:
        ref = await plugin_api.create_chat(session, unique_id("voice"), title="Voice")
        chat = await session.get(Chat, ref.id)
        assert chat is not None
        chat.approval_policy = policy
        await session.commit()
        if rule is not None:
            await approval_rules.create_rule(
                session, effect=rule, server="workiq", tool="fetch", scope="chat", chat_id=chat.id
            )
    return ref


async def _fetch(conversation: Any = None, **kwargs: Any) -> str:
    async with SessionLocal() as session:
        if conversation is None:
            return await plugin_api.call_tool(session, server="workiq", tool="fetch", **kwargs)
        return await plugin_api.call_tool(session, conversation, "workiq", "fetch", **kwargs)


async def test_a_read_the_topic_s_rules_allow_runs_though_the_plugin_s_chat_would_hold_it(
    workiq: Called,
) -> None:
    topic = await _topic("manual", RULE_ALLOW)
    chat = await _plugin_chat("manual")
    assert await _fetch(topic) == "9 réunions"
    assert workiq == [("workiq", "fetch", {})]
    with pytest.raises(plugin_api.PluginConversationError, match="approval"):
        await _fetch(chat)
    assert len(workiq) == 1


@pytest.mark.parametrize(
    ("policy", "rule"),
    [("manual", None), ("autonomous", RULE_ASK)],
    ids=["manual-policy", "ask-rule"],
)
async def test_a_read_the_topic_s_rules_hold_is_refused_though_the_plugin_s_chat_allows_it(
    workiq: Called, policy: str, rule: str | None
) -> None:
    topic = await _topic(policy, rule)
    chat = await _plugin_chat("autonomous", RULE_ALLOW)
    with pytest.raises(plugin_api.PluginConversationError, match="approval"):
        await _fetch(topic)
    assert workiq == []
    assert await _fetch(chat.id) == "9 réunions"


async def test_a_chat_id_still_follows_that_chat_s_rules(workiq: Called) -> None:
    allowed = await _plugin_chat("manual", RULE_ALLOW)
    held = await _plugin_chat("autonomous", RULE_ASK)
    assert await _fetch(allowed.id) == "9 réunions"
    assert await _fetch(chat_id=allowed.id) == "9 réunions"
    assert await _fetch(allowed) == "9 réunions"
    for form in ({"conversation": held.id}, {"chat_id": held.id}):
        with pytest.raises(plugin_api.PluginConversationError, match="approval"):
            await _fetch(**form)
    assert len(workiq) == 3


async def test_a_conversation_that_is_not_a_topic_or_chat_of_its_own_is_refused(
    workiq: Called,
) -> None:
    topic = await _topic("autonomous")
    stale = dataclasses.replace(topic, public_id="gone")
    agent = dataclasses.replace(topic, kind="agent")
    for conversation, why in ((stale, "not found"), (agent, "agent"), (2**31, "not found")):
        with pytest.raises(plugin_api.PluginConversationError, match=why):
            await _fetch(conversation)
    assert workiq == []

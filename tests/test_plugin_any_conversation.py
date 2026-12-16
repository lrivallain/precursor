"""A plugin's voice session in any topic or chat (#657): delegated turns, kind
lines, approvals, and the conversations it took part in."""

from __future__ import annotations

import dataclasses

import pytest
from sqlalchemy import select

from precursor import plugin_api
from precursor.backend.clock import utcnow
from precursor.backend.db import SessionLocal
from precursor.backend.models import Chat, Message, MessageRole, Topic
from precursor.backend.models.tool_approval import ToolApproval
from tests import test_topic_turn as fakes
from tests.support import unique_id
from tests.test_plugin_approvals import _intents
from tests.test_topic_turn import enabled_servers  # noqa: F401

pytestmark = pytest.mark.usefixtures("enabled_servers")


async def _topic(*, policy: str | None = None) -> plugin_api.ConversationRef:
    async with SessionLocal() as session:
        topic = Topic(title=unique_id("Voice topic "), slug=unique_id("voice-"))
        topic.approval_policy = policy
        session.add(topic)
        await session.commit()
        ref = await plugin_api.find_conversation(session, topic.public_id)
    assert ref is not None and ref.kind == "topic"
    return ref


async def _rows(topic_id: int) -> list[Message]:
    async with SessionLocal() as session:
        found = await session.execute(
            select(Message).where(Message.topic_id == topic_id).order_by(Message.id)
        )
        return list(found.scalars())


async def test_a_delegated_turn_in_a_topic_is_heard_as_written(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fakes._install_provider(monkeypatch, fakes._ScriptedProvider(fakes._answer("Il fait beau.")))
    fakes._install_mcp(monkeypatch)
    topic = await _topic()
    heard: list[str] = []

    async def listen(text: str) -> None:
        heard.append(text)

    answer = await plugin_api.ask_assistant(
        topic, "Quel temps fait-il ?", kind="jarvis.delegated", on_text=listen
    )

    assert answer == plugin_api.AssistantAnswer("Il fait beau.", False)
    assert "".join(heard) == "Il fait beau."
    asked, replied = await _rows(topic.id)
    assert (asked.role, asked.content, asked.kind) == (
        MessageRole.USER,
        "Quel temps fait-il ?",
        "jarvis.delegated",
    )
    assert (replied.role, replied.content) == (MessageRole.ASSISTANT, "Il fait beau.")


async def test_a_kind_line_is_stored_and_read_back_in_a_topic() -> None:
    topic = await _topic()
    async with SessionLocal() as session:
        await plugin_api.append_message(session, topic, "user", "Bonjour", kind="jarvis.voice")
        await plugin_api.append_message(session, topic, "assistant", "  ")
        await plugin_api.append_message(session, topic, "assistant", "Salut !", kind="jarvis.voice")
        lines = await plugin_api.recent_messages(session, topic)
        read = await plugin_api.read_conversation(session, topic.public_id)
    expected = [("user", "Bonjour", "jarvis.voice"), ("assistant", "Salut !", "jarvis.voice")]
    assert [(x.role, x.content, x.kind) for x in lines] == expected
    assert [(x.role, x.content, x.kind) for x in read] == expected


async def test_a_reference_that_no_longer_names_its_row_is_refused() -> None:
    topic = await _topic()
    stale = dataclasses.replace(topic, public_id="gone")
    agent = dataclasses.replace(topic, kind="agent")
    async with SessionLocal() as session:
        with pytest.raises(plugin_api.PluginConversationError, match="topic not found"):
            await plugin_api.append_message(session, stale, "user", "lost")
        with pytest.raises(plugin_api.PluginConversationError, match="topic not found"):
            await plugin_api.recent_messages(session, stale)
        with pytest.raises(plugin_api.PluginConversationError, match="not an agent"):
            await plugin_api.append_message(session, agent, "user", "lost")
    with pytest.raises(plugin_api.PluginConversationError, match="topic not found"):
        await plugin_api.ask_assistant(stale, "lost")
    assert await _rows(topic.id) == []


async def test_an_approval_in_a_topic_is_answered_and_resumed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = fakes._ScriptedProvider(_intents("i1"), fakes._answer("Label added."))
    fakes._install_provider(monkeypatch, provider)
    fakes._install_mcp(monkeypatch)
    topic = await _topic(policy="balanced")
    owner = unique_id("plugin")

    assert (await plugin_api.ask_assistant(topic, "Go", kind="jarvis.delegated")).awaiting_approval
    async with SessionLocal() as session:
        (waiting,) = await plugin_api.pending_approvals(session, owner, topic)
        # Asked by someone who is there: no unattended deadline.
        assert waiting.kind == "intent" and waiting.expires_at is None
        assert (
            await plugin_api.decide_approval(session, owner, topic, waiting.id, approve=True) == 0
        )
        assert await plugin_api.pending_approvals(session, owner, topic) == []

    heard: list[str] = []

    async def listen(text: str) -> None:
        heard.append(text)

    answer = await plugin_api.resume_assistant(owner, topic, on_text=listen)
    assert answer == plugin_api.AssistantAnswer("Label added.", False)
    assert "".join(heard) == "Label added."
    assert [r.role for r in await _rows(topic.id)] == [
        MessageRole.USER,
        MessageRole.ASSISTANT,
        MessageRole.TOOL,
        MessageRole.ASSISTANT,
    ]


async def test_a_new_turn_in_a_topic_moves_on_from_a_parked_approval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provider = fakes._ScriptedProvider(_intents("i1"), fakes._answer("Fine."))
    fakes._install_provider(monkeypatch, provider)
    fakes._install_mcp(monkeypatch)
    topic = await _topic(policy="balanced")
    assert (await plugin_api.ask_assistant(topic, "Go")).awaiting_approval

    answer = await plugin_api.ask_assistant(topic, "Never mind")
    assert answer == plugin_api.AssistantAnswer("Fine.", False)
    async with SessionLocal() as session:
        assert await plugin_api.pending_approvals(session, "plugin", topic) == []
        rows = await session.execute(select(ToolApproval).where(ToolApproval.topic_id == topic.id))
        assert [r.executed for r in rows.scalars()] == [True]


async def test_plugin_conversations_lists_topics_and_chats_by_kind_prefix() -> None:
    ns = unique_id("p")
    topic = await _topic()
    archived = await _topic()
    async with SessionLocal() as session:
        chat = await plugin_api.create_chat(session, unique_id("owner"), title="Voice")
        other = await plugin_api.create_chat(session, unique_id("owner"), title="Other")
        await plugin_api.append_message(session, chat, "user", "Earlier", kind=f"{ns}.voice")
        await plugin_api.append_message(session, other, "user", "Not ours", kind=f"{ns}x.voice")
        await plugin_api.append_message(session, other, "user", "Not ours", kind="axb.voice")
        await plugin_api.append_message(session, archived, "user", "Hidden", kind=f"{ns}.voice")
        await plugin_api.append_message(session, topic, "user", "Hi", kind=f"{ns}.heard")
        row = await session.get(Topic, archived.id)
        assert row is not None
        row.archived_at = utcnow()
        await session.commit()
        # The chat's newest message, whoever wrote it, moves it up.
        await plugin_api.append_message(session, chat, "assistant", "Typed later")

        found = await plugin_api.plugin_conversations(session, f"{ns}.")
        assert [(c.conversation.kind, c.conversation.id) for c in found] == [
            ("chat", chat.id),
            ("topic", topic.id),
        ]
        assert found[0].conversation.title == "Voice"
        assert found[0].last_activity.tzinfo is not None
        assert found[0].last_activity > found[1].last_activity
        assert len(await plugin_api.plugin_conversations(session, f"{ns}.", limit=1)) == 1
        # "_" is a LIKE wildcard: escaped, it matches only itself.
        assert await plugin_api.plugin_conversations(session, "a_b.") == []
        for bad in (ns, f"{ns}.voice", "Jarvis.", ".", f"{ns}%."):
            with pytest.raises(plugin_api.PluginConversationError, match="kind prefix"):
                await plugin_api.plugin_conversations(session, bad)


async def _parking_chat(
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[str, plugin_api.ConversationRef]:
    """A new plugin's chat whose first turn parks on an intent, then answers "Done."."""
    provider = fakes._ScriptedProvider(_intents("i1"), fakes._answer("Done."))
    fakes._install_provider(monkeypatch, provider)
    fakes._install_mcp(monkeypatch)
    owner = unique_id("plugin")
    async with SessionLocal() as session:
        ref = await plugin_api.create_chat(session, owner, title="Voice")
        chat = await session.get(Chat, ref.id)
        assert chat is not None
        chat.approval_policy = "balanced"
        await session.commit()
    return owner, ref


async def test_the_chat_id_forms_still_work(monkeypatch: pytest.MonkeyPatch) -> None:
    owner, ref = await _parking_chat(monkeypatch)
    async with SessionLocal() as session:
        await plugin_api.append_chat_message(session, ref.id, "user", "Hi", kind="jarvis.voice")
        assert await plugin_api.recent_chat_messages(session, ref.id) == (
            await plugin_api.recent_messages(session, ref)
        )

    assert (await plugin_api.ask_assistant(ref.id, "Go")).awaiting_approval
    async with SessionLocal() as session:
        (waiting,) = await plugin_api.pending_approvals(session, owner, ref.id)
        assert await plugin_api.pending_approvals(session, owner, ref) == [waiting]
        await plugin_api.decide_approval(session, owner, ref.id, waiting.id, approve=True)
    assert (await plugin_api.resume_assistant(owner, ref.id)).reply == "Done."
    with pytest.raises(plugin_api.PluginConversationError, match="ConversationRef or a chat id"):
        await plugin_api.ask_assistant("not-an-id", "Go")  # type: ignore[arg-type]


async def test_a_resume_runs_on_the_model_it_is_given(monkeypatch: pytest.MonkeyPatch) -> None:
    from precursor.backend.services import conversation_turn

    provider = fakes._ScriptedProvider(_intents("i1"), fakes._answer("Done."))
    fakes._install_provider(monkeypatch, provider)
    fakes._install_mcp(monkeypatch)
    topic = await _topic(policy="balanced")
    fast = {"provider": fakes._FAKE_PROVIDER, "model": "fast-model", "reasoning_effort": "low"}
    assert (await plugin_api.ask_assistant(topic, "Go", model=fast)).awaiting_approval
    async with SessionLocal() as session:
        (waiting,) = await plugin_api.pending_approvals(session, "plugin", topic)
        await plugin_api.decide_approval(session, "plugin", topic, waiting.id, approve=True)

    real = conversation_turn.resolve_turn_settings
    given: list[object] = []

    async def spy(session: object, **kwargs: object) -> object:
        given.append(kwargs.get("selection"))
        # The fake provider stands in for whatever the selection names.
        return await real(session, **{**kwargs, "selection": None})  # type: ignore[arg-type]

    monkeypatch.setattr(conversation_turn, "resolve_turn_settings", spy)
    assert (await plugin_api.resume_assistant("plugin", topic, model=fast)).reply == "Done."
    assert [getattr(s, "model", None) for s in given] == ["fast-model"]
    async with SessionLocal() as session:
        row = await session.get(Topic, topic.id)
        assert row is not None and row.llm_selection is None


async def test_a_conversation_replaced_while_waiting_gets_no_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The turn checks the public id itself: SQLite may reuse a row's id while
    a busy conversation is waited for, after the upfront check passed."""
    from precursor.backend.services import plugin_conversations

    fakes._install_provider(monkeypatch, fakes._ScriptedProvider(fakes._answer("Lost.")))
    fakes._install_mcp(monkeypatch)
    topic = await _topic()
    replaced = dataclasses.replace(topic, public_id="an-older-row")

    async def passes(_session: object, _conversation: object) -> None:
        return None

    monkeypatch.setattr(plugin_conversations, "load_target", passes)
    with pytest.raises(plugin_api.PluginConversationError, match="topic not found"):
        await plugin_api.ask_assistant(replaced, "Not for this topic")
    assert await _rows(topic.id) == []


async def test_chat_id_is_still_accepted_by_keyword(monkeypatch: pytest.MonkeyPatch) -> None:
    owner, ref = await _parking_chat(monkeypatch)

    assert (await plugin_api.ask_assistant(chat_id=ref.id, prompt="Go")).awaiting_approval
    async with SessionLocal() as session:
        (waiting,) = await plugin_api.pending_approvals(session, owner, chat_id=ref.id)
        await plugin_api.decide_approval(
            session, owner, chat_id=ref.id, approval_id=waiting.id, approve=True
        )
        with pytest.raises(TypeError, match="both chat_id and conversation"):
            await plugin_api.pending_approvals(session, owner, chat_id=ref.id, conversation=ref)
    assert (await plugin_api.resume_assistant(owner, chat_id=ref.id)).reply == "Done."

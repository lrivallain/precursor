"""Conversations and Speech credentials offered to plugins through ``plugin_api``."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy import func, select

from precursor import plugin_api
from precursor.backend.db import SessionLocal, init_db
from precursor.backend.models import Chat, Message, Topic
from precursor.backend.services import stt
from precursor.backend.services.speech_settings import SpeechConfig
from precursor.backend.services.sub_sessions import runner
from precursor.backend.services.sub_sessions import spawn as spawn_module
from precursor.backend.services.sub_sessions.common import SubSessionError
from tests.support import unique_id


@pytest.fixture(autouse=True)
async def _db() -> None:
    await init_db()


async def test_ensure_chat_creates_once_and_reapplies_the_prompt() -> None:
    owner = unique_id("owner")
    async with SessionLocal() as session:
        first = await plugin_api.ensure_chat(
            session, owner, title="Voice", system_prompt="Be brief"
        )
        again = await plugin_api.ensure_chat(
            session, owner, title="Voice", system_prompt="Be brief"
        )
        assert again == first
        assert first.kind == "chat" and first.url.endswith(first.public_id)

        chat = await session.get(Chat, first.id)
        assert chat is not None
        chat.description = "edited"
        await session.commit()

        await plugin_api.ensure_chat(session, owner, title="Voice", system_prompt="Be brief")
        await session.refresh(chat)
        assert chat.description == "Be brief"
        assert chat.description_as_system_prompt is True


async def test_ensure_chat_is_recreated_after_a_delete() -> None:
    owner = unique_id("owner")
    async with SessionLocal() as session:
        first = await plugin_api.ensure_chat(session, owner, title="Voice")
        chat = await session.get(Chat, first.id)
        await session.delete(chat)
        await session.commit()

        again = await plugin_api.ensure_chat(session, owner, title="Voice")
        assert again.public_id != first.public_id


async def test_a_reused_id_is_not_adopted_after_a_delete() -> None:
    owner = unique_id("owner")
    async with SessionLocal() as session:
        first = await plugin_api.ensure_chat(session, owner, title="Voice", system_prompt="P")
        await session.delete(await session.get(Chat, first.id))
        await session.commit()
        other = Chat(title=unique_id("other"), slug=unique_id("s"), description="mine")
        session.add(other)
        await session.commit()

        again = await plugin_api.ensure_chat(session, owner, title="Voice", system_prompt="P")
        await session.refresh(other)
    assert again.public_id not in (first.public_id, other.public_id)
    assert other.description == "mine"


async def test_search_content_is_empty_without_hits(monkeypatch: pytest.MonkeyPatch) -> None:
    from precursor.backend.services.iq import retrieve as retrieve_module

    async def nothing(query: str, **_kw: Any) -> Any:
        return retrieve_module.RetrieveResult(query=query, markdown="No Precursor content matched.")

    monkeypatch.setattr(retrieve_module, "retrieve", nothing)
    assert await plugin_api.search_content("budget") == ""


async def test_messages_are_appended_and_read_back_in_order() -> None:
    async with SessionLocal() as session:
        ref = await plugin_api.ensure_chat(session, unique_id("owner"), title="Voice")
        await plugin_api.append_chat_message(session, ref.id, "user", "Bonjour")
        await plugin_api.append_chat_message(session, ref.id, "assistant", "  ")
        await plugin_api.append_chat_message(session, ref.id, "assistant", "Salut !")

        lines = await plugin_api.recent_chat_messages(session, ref.id)
        assert [(line.role, line.content) for line in lines] == [
            ("user", "Bonjour"),
            ("assistant", "Salut !"),
        ]
        assert len(await plugin_api.recent_chat_messages(session, ref.id, limit=1)) == 1

        with pytest.raises(plugin_api.PluginConversationError):
            await plugin_api.append_chat_message(session, 10**9, "user", "lost")


async def test_a_plugin_kind_is_stored_and_read_by_its_role() -> None:
    from precursor.backend.services.conversation_turn import load_model_history

    async with SessionLocal() as session:
        ref = await plugin_api.ensure_chat(session, unique_id("owner"), title="Voice")
        await plugin_api.append_chat_message(
            session, ref.id, "user", "Bonjour", kind="jarvis.voice"
        )
        await plugin_api.append_chat_message(
            session, ref.id, "assistant", "Salut !", kind="jarvis.voice"
        )
        rows = (
            await session.scalars(
                select(Message).where(Message.chat_id == ref.id).order_by(Message.id)
            )
        ).all()
        assert [(m.role.value, m.kind) for m in rows] == [
            ("user", "jarvis.voice"),
            ("assistant", "jarvis.voice"),
        ]
        history = await load_model_history(session, "chat", ref.id)
    assert [(m.role, m.content) for m in history] == [("user", "Bonjour"), ("assistant", "Salut !")]


@pytest.mark.parametrize(
    "kind",
    [
        "compaction",
        "wakeup",
        "voice",
        "Jarvis.voice",
        "jarvis.",
        ".voice",
        "jarvis voice",
        "a." + "b" * 31,
    ],
)
async def test_a_kind_must_be_namespaced_and_fit(kind: str) -> None:
    async with SessionLocal() as session:
        ref = await plugin_api.ensure_chat(session, unique_id("owner"), title="Voice")
        with pytest.raises(plugin_api.PluginConversationError):
            await plugin_api.append_chat_message(session, ref.id, "user", "Bonjour", kind=kind)
        count = await session.scalar(
            select(func.count()).select_from(Message).where(Message.chat_id == ref.id)
        )
    assert count == 0


@pytest.mark.parametrize("route", ["chats", "topics"])
def test_a_plugin_kind_reaches_the_messages_payload(route: str) -> None:
    """Topics and chats draw a plugin's rows from the same payload (author, edge, badge)."""
    from fastapi.testclient import TestClient

    from precursor.backend.main import create_app

    with TestClient(create_app()) as client:

        async def _go() -> int:
            async with SessionLocal() as session:
                if route == "chats":
                    ref = await plugin_api.ensure_chat(session, unique_id("owner"), title="Voice")
                else:
                    topic = Topic(title=unique_id("topic"), slug=unique_id("s"))
                    session.add(topic)
                    await session.commit()
                    found = await plugin_api.find_conversation(session, topic.public_id)
                    assert found is not None
                    ref = found
                await plugin_api.append_message(
                    session, ref, "assistant", "Salut !", kind="my-plugin.spoken_2"
                )
                return ref.id

        container_id = asyncio.run(_go())
        rows = client.get(f"/api/{route}/{container_id}/messages").json()
    assert [(m["role"], m["kind"]) for m in rows] == [("assistant", "my-plugin.spoken_2")]


def test_a_bare_steps_turn_falls_back_to_a_line_a_plugin_heard(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from fastapi.testclient import TestClient

    from precursor.backend.main import create_app
    from tests.test_step_plans import _fake_llm

    _fake_llm(monkeypatch)
    with TestClient(create_app()) as client:

        async def _go() -> int:
            async with SessionLocal() as session:
                ref = await plugin_api.ensure_chat(session, unique_id("owner"), title="Voice")
                await plugin_api.append_chat_message(session, ref.id, "user", "Typed earlier")
                await plugin_api.append_chat_message(
                    session, ref.id, "user", "Plan the migration", kind="jarvis.heard"
                )
                await plugin_api.append_chat_message(session, ref.id, "user", "/steps")
                return ref.id

        chat_id = asyncio.run(_go())
        plan = client.post("/api/step-plans", json={"chat_id": chat_id, "propose": False}).json()
    assert plan["source_text"] == "Plan the migration"


async def test_recent_conversations_lists_topics_and_chats_but_not_archived_or_excluded() -> None:
    from precursor.backend.clock import utcnow

    async with SessionLocal() as session:
        topic = Topic(title=unique_id("topic"), slug=unique_id("s"))
        archived = Chat(title=unique_id("old"), slug=unique_id("s"), archived_at=utcnow())
        step_chat = Chat(title=unique_id("step"), slug=unique_id("s"), step_id=10**9)
        own = await plugin_api.ensure_chat(session, unique_id("owner"), title="Voice")
        session.add_all([topic, archived, step_chat])
        await session.commit()

        found = await plugin_api.recent_conversations(session, limit=50, exclude_chat_id=own.id)
        titles = {ref.title for ref in found}
        assert topic.title in titles
        assert archived.title not in titles
        assert step_chat.title not in titles
        assert own.id not in {ref.id for ref in found if ref.kind == "chat"}


async def test_start_conversation_runs_a_parentless_sub_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started: list[tuple[str, str]] = []
    monkeypatch.setattr(
        runner, "start_turn", lambda conv, prompt, **_kw: started.append((conv.public_id, prompt))
    )
    async with SessionLocal() as session:
        ref = await plugin_api.start_conversation(session, "chat", "Explore X", title="Deep dive")
        chat = await session.get(Chat, ref.id)
    assert ref.kind == "chat" and ref.title == "Deep dive" and chat is not None
    assert ref.url.endswith(ref.public_id)
    assert started in ([(ref.public_id, "Explore X")], [])  # [] when the run limit queued it


async def test_start_conversation_refusals_become_plugin_errors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def refuse(_session: Any, **_kwargs: Any) -> None:
        raise SubSessionError("Agents mode is disabled")

    monkeypatch.setattr(spawn_module, "spawn", refuse)
    async with SessionLocal() as session:
        with pytest.raises(plugin_api.PluginConversationError):
            await plugin_api.start_conversation(session, "agent", "Do it")
        with pytest.raises(plugin_api.PluginConversationError):
            await plugin_api.start_conversation(session, "chat", "  ")


async def test_ensure_chat_is_safe_to_call_twice_at_once() -> None:
    owner = unique_id("owner")

    async def one() -> int:
        async with SessionLocal() as session:
            return (await plugin_api.ensure_chat(session, owner, title="Voice")).id

    first, second = await asyncio.gather(one(), one())
    assert first == second


async def test_an_archived_chat_is_replaced() -> None:
    from precursor.backend.clock import utcnow

    owner = unique_id("owner")
    async with SessionLocal() as session:
        first = await plugin_api.ensure_chat(session, owner, title="Voice")
        chat = await session.get(Chat, first.id)
        assert chat is not None
        chat.archived_at = utcnow()
        await session.commit()
        again = await plugin_api.ensure_chat(session, owner, title="Voice")
    assert again.id != first.id


async def test_search_content_skips_an_empty_query() -> None:
    assert await plugin_api.search_content("  ") == ""


def _config(**overrides: Any) -> SpeechConfig:
    base: dict[str, Any] = {
        "endpoint": "https://my-speech.cognitiveservices.azure.com/",
        "auth": "key",
        "key": "secret",
        "tenant": "",
        "resource_id": "",
    }
    return SpeechConfig(**{**base, **overrides})


async def test_speech_service_auth_with_a_key() -> None:
    auth = await stt.speech_service_auth(_config(), "fr-FR")
    assert auth.host == "my-speech.cognitiveservices.azure.com"
    assert auth.headers == {"api-key": "secret", "Ocp-Apim-Subscription-Key": "secret"}
    assert auth.language == "fr-FR"


async def test_speech_service_auth_with_the_azure_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    def provider(_tenant: str, _resource: str) -> Any:
        async def get() -> str:
            return "entra"

        return get

    monkeypatch.setattr(stt, "_token_provider", provider)
    auth = await stt.speech_service_auth(_config(auth="azure_cli", key=""))
    assert auth.headers == {"Authorization": "Bearer entra"}


async def test_a_signed_out_cli_is_a_speech_auth_error(monkeypatch: pytest.MonkeyPatch) -> None:
    from precursor.backend.services.azure_cli import AzureCliError

    def provider(_tenant: str, _resource: str) -> Any:
        async def get() -> str:
            raise AzureCliError("Run az login")

        return get

    monkeypatch.setattr(stt, "_token_provider", provider)
    with pytest.raises(plugin_api.SpeechAuthError, match="az login"):
        await stt.speech_service_auth(_config(auth="azure_cli", key=""))


@pytest.mark.parametrize(
    "config",
    [
        _config(endpoint=""),
        _config(auth="azure_cli", endpoint="https://westeurope.api.cognitive.microsoft.com/"),
    ],
)
async def test_speech_service_auth_refuses_what_cannot_work(config: SpeechConfig) -> None:
    with pytest.raises(plugin_api.SpeechAuthError):
        await stt.speech_service_auth(config)

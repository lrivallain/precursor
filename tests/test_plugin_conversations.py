"""Conversations and Speech credentials offered to plugins through ``plugin_api``."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import HTTPException

from precursor import plugin_api
from precursor.backend.db import SessionLocal, init_db
from precursor.backend.models import Chat, Topic
from precursor.backend.services import stt
from precursor.backend.services.speech_settings import SpeechConfig
from precursor.backend.services.sub_sessions import spawn as spawn_module
from precursor.backend.services.sub_sessions.common import Conversation, SubSessionError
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


async def test_recent_conversations_lists_topics_and_chats_but_not_archived_or_excluded() -> None:
    from precursor.backend.clock import utcnow

    async with SessionLocal() as session:
        topic = Topic(title=unique_id("topic"), slug=unique_id("s"))
        archived = Chat(title=unique_id("old"), slug=unique_id("s"), archived_at=utcnow())
        own = await plugin_api.ensure_chat(session, unique_id("owner"), title="Voice")
        session.add_all([topic, archived])
        await session.commit()

        found = await plugin_api.recent_conversations(session, limit=50, exclude_chat_id=own.id)
        titles = {ref.title for ref in found}
        assert topic.title in titles
        assert archived.title not in titles
        assert own.id not in {ref.id for ref in found if ref.kind == "chat"}


async def test_start_conversation_spawns_without_a_parent(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: dict[str, Any] = {}

    async def fake_spawn(_session: Any, **kwargs: Any) -> tuple[Conversation, None]:
        seen.update(kwargs)
        row = Topic(title="Deep dive", slug="deep")
        return Conversation("topic", 7, "pub7", "Deep dive", row), None

    monkeypatch.setattr(spawn_module, "spawn", fake_spawn)
    async with SessionLocal() as session:
        ref = await plugin_api.start_conversation(session, "topic", "Explore X", title="Deep dive")
    assert (ref.kind, ref.id, ref.public_id) == ("topic", 7, "pub7")
    assert seen["notify_parent"] is False and "parent_public_id" not in seen


@pytest.mark.parametrize(
    "error", [SubSessionError("too many"), HTTPException(409, "Agents mode is disabled")]
)
async def test_start_conversation_refusals_become_plugin_errors(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    async def refuse(_session: Any, **_kwargs: Any) -> None:
        raise error

    monkeypatch.setattr(spawn_module, "spawn", refuse)
    async with SessionLocal() as session:
        with pytest.raises(plugin_api.PluginConversationError):
            await plugin_api.start_conversation(session, "agent", "Do it")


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
    assert auth.headers == {"api-key": "secret"}
    assert auth.language == "fr-FR"


async def test_speech_service_auth_with_the_azure_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    def provider(_tenant: str, _resource: str) -> Any:
        async def get() -> str:
            return "entra"

        return get

    monkeypatch.setattr(stt, "_token_provider", provider)
    auth = await stt.speech_service_auth(_config(auth="azure_cli", key=""))
    assert auth.headers == {"Authorization": "Bearer entra"}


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

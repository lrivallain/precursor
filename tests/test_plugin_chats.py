"""Chats a plugin creates and lists (one per voice session, say), and its view of the tool servers."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from precursor import plugin_api
from precursor.backend.db import SessionLocal, init_db
from precursor.backend.models import Chat
from precursor.backend.services import canvases, plugin_chats, plugin_tools, turn_lifecycle
from tests.support import unique_id


@pytest.fixture(autouse=True)
async def _db() -> None:
    await init_db()


async def test_a_plugin_lists_its_chats_newest_first_and_only_its_own() -> None:
    owner, other = unique_id("owner"), unique_id("other")
    async with SessionLocal() as session:
        first = await plugin_api.create_chat(session, owner, title="One", system_prompt="Be brief.")
        second = await plugin_api.create_chat(session, owner, title="Two")
        await plugin_api.create_chat(session, other, title="Not mine")
        listed = await plugin_api.owned_chats(session, owner)
        row = await session.get(Chat, first.id)
    assert [c.chat.public_id for c in listed] == [second.public_id, first.public_id]
    assert row is not None and row.description_as_system_prompt


async def test_the_chat_last_spoken_in_comes_first() -> None:
    owner = unique_id("owner")
    async with SessionLocal() as session:
        old = await plugin_api.create_chat(session, owner, title="Old")
        await plugin_api.create_chat(session, owner, title="New")
        await plugin_api.append_chat_message(session, old.id, "user", "Back to this one")
        listed = await plugin_api.owned_chats(session, owner)
    assert listed[0].chat.public_id == old.public_id
    assert listed[0].updated_at >= listed[1].updated_at


async def test_renamed_and_archived_chats() -> None:
    owner = unique_id("owner")
    async with SessionLocal() as session:
        chat = await plugin_api.create_chat(session, owner, title="Session")
        await plugin_api.rename_chat(session, owner, chat.public_id, "Budget 2027")
        assert (await plugin_api.owned_chats(session, owner))[0].chat.title == "Budget 2027"
        await plugin_api.archive_chat(session, owner, chat.public_id)
        assert await plugin_api.owned_chats(session, owner) == []


async def test_only_an_empty_chat_is_discarded() -> None:
    owner = unique_id("owner")
    async with SessionLocal() as session:
        empty = await plugin_api.create_chat(session, owner, title="Empty")
        used = await plugin_api.create_chat(session, owner, title="Used")
        await plugin_api.append_chat_message(session, used.id, "user", "Bonjour")
        assert await plugin_api.discard_chat(session, owner, empty.public_id)
        assert not await plugin_api.discard_chat(session, owner, used.public_id)
        assert await session.get(Chat, empty.id) is None
        listed = await plugin_api.owned_chats(session, owner)
    assert [c.chat.public_id for c in listed] == [used.public_id]


async def test_discarding_a_chat_removes_its_canvases() -> None:
    owner = unique_id("owner")
    async with SessionLocal() as session:
        chat = await plugin_api.create_chat(session, owner, title="Drawn")
        canvas = await plugin_api.write_html_canvas(session, chat.public_id, "Chart", "<p>x</p>")
        assert (canvases.canvas_root() / canvas.path).exists()
        assert await plugin_api.discard_chat(session, owner, chat.public_id)
    assert not (canvases.canvas_root() / canvas.path).exists()


async def test_a_chat_with_a_turn_starting_is_kept() -> None:
    owner = unique_id("owner")
    async with SessionLocal() as session:
        chat = await plugin_api.create_chat(session, owner, title="Busy")
        with turn_lifecycle.reserved("chat", chat.id):
            assert not await plugin_api.discard_chat(session, owner, chat.public_id)
        assert await session.get(Chat, chat.id) is not None


async def test_a_chat_the_user_pinned_is_kept() -> None:
    owner = unique_id("owner")
    async with SessionLocal() as session:
        ref = await plugin_api.create_chat(session, owner, title="Pinned")
        chat = await session.get(Chat, ref.id)
        assert chat is not None
        chat.pinned = True
        await session.commit()
        assert not await plugin_api.discard_chat(session, owner, ref.public_id)


async def test_a_chat_deleted_in_the_app_leaves_the_list() -> None:
    owner = unique_id("owner")
    async with SessionLocal() as session:
        ref = await plugin_api.create_chat(session, owner, title="Gone")
        chat = await session.get(Chat, ref.id)
        await session.delete(chat)
        await session.commit()
        assert not await plugin_api.discard_chat(session, owner, ref.public_id)
        with pytest.raises(plugin_api.PluginConversationError):
            await plugin_api.discard_chat(session, owner, ref.public_id)


async def test_a_plugin_cannot_touch_a_chat_it_does_not_own() -> None:
    async with SessionLocal() as session:
        chat = await plugin_api.create_chat(session, unique_id("a"), title="A")
        with pytest.raises(plugin_api.PluginConversationError):
            await plugin_api.rename_chat(session, unique_id("b"), chat.public_id, "Mine now")


async def test_tool_servers_are_the_enabled_ones_with_known_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    schema = {"type": "object", "properties": {"id": {"type": "string"}}}

    def entry(name: str, state: str, tools: list[str]) -> Any:
        return SimpleNamespace(
            name=name,
            state=state,
            tools=[
                SimpleNamespace(
                    name=t,
                    description=f"{t} does things.\nMore.",
                    read_only=t.startswith("get_"),
                    input_schema=schema,
                )
                for t in tools
            ],
        )

    entries = [
        entry("home", "connected", ["get_state"]),
        entry("off", "connected", ["x"]),
        entry("broken", "error", ["y"]),
        entry("empty", "connected", []),
        entry(
            "precursor",
            "connected",
            ["post_message", "read_workspace_file", "list_topics", "write_canvas"],
        ),
    ]
    manager = SimpleNamespace(list_entries=lambda: entries)
    monkeypatch.setattr(plugin_tools, "get_mcp_client_manager", lambda: manager)

    async def enabled(_session: Any) -> dict[str, bool]:
        return {"home": True, "broken": True, "empty": True, "precursor": True}

    monkeypatch.setattr(plugin_tools, "resolve_mcp_enabled", enabled)
    async with SessionLocal() as session:
        servers = await plugin_api.tool_servers(session)
    assert [(s.name, [(t.name, t.description) for t in s.tools]) for s in servers] == [
        ("home", [("get_state", "get_state does things.")]),
        # Only what an ask_assistant turn keeps of Precursor's own server:
        # its workspace file and canvas tools (#669).
        (
            "precursor",
            [
                ("read_workspace_file", "read_workspace_file does things."),
                ("write_canvas", "write_canvas does things."),
            ],
        ),
    ]
    # What a plugin needs to call one itself: whether it may, and its arguments.
    home, precursor = (s.tools[0] for s in servers)
    assert (home.read_only, home.input_schema) == (True, schema)
    assert precursor.read_only is True  # a built-in read, by Precursor's own list
    # A canvas write needs no approval in balanced mode, but it does write.
    assert servers[1].tools[1].read_only is False


async def test_a_line_cannot_land_in_a_chat_being_discarded(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = unique_id("owner")
    async with SessionLocal() as session:
        ref = await plugin_api.create_chat(session, owner, title="Race")
    checking, go_on = asyncio.Event(), asyncio.Event()
    real_used = plugin_chats._used

    async def slow_used(session: Any, chat: Any) -> bool:
        checking.set()
        await go_on.wait()
        return await real_used(session, chat)

    monkeypatch.setattr(plugin_chats, "_used", slow_used)

    async def discard() -> bool:
        async with SessionLocal() as session:
            return await plugin_api.discard_chat(session, owner, ref.public_id)

    async def append() -> None:
        async with SessionLocal() as session:
            await plugin_api.append_chat_message(session, ref.id, "user", "late")

    discarding = asyncio.create_task(discard())
    await checking.wait()
    appending = asyncio.create_task(append())
    await asyncio.sleep(0.05)
    assert not appending.done()  # held until the discard is over
    go_on.set()
    assert await discarding
    with pytest.raises(plugin_api.PluginConversationError):
        await appending

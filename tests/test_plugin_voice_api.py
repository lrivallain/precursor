"""What a voice plugin needs of plugin_api (#645): a delegated turn's text as it
streams, the tool servers it uses, a direct read-only tool call, line kinds."""

from __future__ import annotations

import contextlib
import dataclasses
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any, ClassVar

import pytest

from precursor import plugin_api
from precursor.backend.db import SessionLocal, init_db
from precursor.backend.services import approvals, plugin_tools, turn
from precursor.backend.services.mcp.client import get_mcp_client_manager
from tests.support import unique_id


@pytest.fixture(autouse=True)
async def _db() -> None:
    await init_db()


async def _chat() -> plugin_api.ConversationRef:
    async with SessionLocal() as session:
        return await plugin_api.ensure_chat(session, unique_id("voice"), title="Voice")


async def test_on_text_hears_the_reply_as_it_streams() -> None:
    chat = await _chat()
    heard: list[str] = []

    async def listen(text: str) -> None:
        heard.append(text)

    answer = await plugin_api.ask_assistant(chat.id, "Bonjour", on_text=listen)
    assert heard
    assert "".join(heard).strip() in answer.reply or answer.reply in "".join(heard)


async def test_a_failing_listener_does_not_stop_the_turn() -> None:
    chat = await _chat()

    async def broken(_text: str) -> None:
        raise RuntimeError("the plugin's own bug")

    answer = await plugin_api.ask_assistant(chat.id, "Bonjour", on_text=broken)
    assert answer.reply


async def test_model_prompt_is_read_but_the_prompt_is_kept() -> None:
    chat = await _chat()
    await plugin_api.ask_assistant(chat.id, "Bonjour", model_prompt="Bonjour (réponds court)")
    async with SessionLocal() as session:
        lines = await plugin_api.recent_chat_messages(session, chat.id)
    assert lines[0].content == "Bonjour"


class _Acquired(Exception):
    """Raised by the fake MCP manager: the servers a turn asked for."""


async def test_servers_keep_only_some_of_the_enabled_ones(monkeypatch: pytest.MonkeyPatch) -> None:
    chat = await _chat()
    real = turn.resolve_turn_settings

    async def settings(session: Any, **kwargs: Any) -> Any:
        found = await real(session, **kwargs)
        return dataclasses.replace(found, enabled_servers=["workiq", "fetch", "playwright"])

    @contextlib.asynccontextmanager
    async def acquired(names: list[str], **_kw: Any) -> AsyncIterator[Any]:
        raise _Acquired(names)
        yield  # pragma: no cover

    monkeypatch.setattr(turn, "resolve_turn_settings", settings)
    monkeypatch.setattr(get_mcp_client_manager(), "acquired", acquired)
    with pytest.raises(_Acquired) as caught:
        await plugin_api.ask_assistant(chat.id, "x", servers=["workiq", "not-enabled"])
    assert caught.value.args[0] == ["workiq"]


def _manager(result: Any, called: list[tuple[str, str, dict[str, Any]]]) -> Any:
    tools = [
        SimpleNamespace(name="fetch", read_only=True, qualified_name="workiq__fetch"),
        SimpleNamespace(
            name="delete_entity", read_only=False, qualified_name="workiq__delete_entity"
        ),
    ]

    class Active:
        unavailable: ClassVar[list[tuple[str, str]]] = []

        async def call_tool(self, server: str, tool: str, args: dict[str, Any]) -> Any:
            called.append((server, tool, args))
            return result

    @contextlib.asynccontextmanager
    async def acquired(_names: list[str], **_kw: Any) -> AsyncIterator[Any]:
        yield Active()

    return SimpleNamespace(get=lambda name: SimpleNamespace(tools=tools), acquired=acquired)


@pytest.fixture
def workiq(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, dict[str, Any]]]:
    called: list[tuple[str, str, dict[str, Any]]] = []
    ok = SimpleNamespace(content=[SimpleNamespace(text="9 réunions")], is_error=False)
    monkeypatch.setattr(plugin_tools, "get_mcp_client_manager", lambda: _manager(ok, called))

    async def enabled(_session: Any) -> dict[str, bool]:
        return {"workiq": True, "precursor": True, "off": False}

    monkeypatch.setattr(plugin_tools, "resolve_mcp_enabled", enabled)
    return called


async def test_call_tool_runs_a_read_only_tool(workiq: list[Any]) -> None:
    chat = await _chat()
    async with SessionLocal() as session:
        text = await plugin_api.call_tool(
            session, chat.id, "workiq", "fetch", {"entityUrls": ["/me"]}
        )
    assert text == "9 réunions"
    assert workiq == [("workiq", "fetch", {"entityUrls": ["/me"]})]


@pytest.mark.parametrize(
    ("server", "tool", "why"),
    [
        ("off", "fetch", "not enabled"),
        ("precursor", "fetch", "not enabled"),
        ("workiq", "nope", "no tool"),
        ("workiq", "delete_entity", "may change data"),
    ],
)
async def test_call_tool_refuses(workiq: list[Any], server: str, tool: str, why: str) -> None:
    chat = await _chat()
    async with SessionLocal() as session:
        with pytest.raises(plugin_api.PluginConversationError, match=why):
            await plugin_api.call_tool(session, chat.id, server, tool)
    assert workiq == []


async def test_call_tool_refuses_what_the_approval_rules_would_hold(
    workiq: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def manual(_session: Any, _kind: str, _id: int) -> approvals.ApprovalGate:
        return approvals.ApprovalGate(policy=approvals.POLICY_MANUAL)

    monkeypatch.setattr(approvals, "build_gate", manual)
    chat = await _chat()
    async with SessionLocal() as session:
        with pytest.raises(plugin_api.PluginConversationError, match="approval"):
            await plugin_api.call_tool(session, chat.id, "workiq", "fetch")
    assert workiq == []


async def test_call_tool_reports_an_error_result(monkeypatch: pytest.MonkeyPatch) -> None:
    called: list[Any] = []
    failed = SimpleNamespace(content=[SimpleNamespace(text="401")], is_error=True)
    monkeypatch.setattr(plugin_tools, "get_mcp_client_manager", lambda: _manager(failed, called))

    async def enabled(_session: Any) -> dict[str, bool]:
        return {"workiq": True}

    monkeypatch.setattr(plugin_tools, "resolve_mcp_enabled", enabled)
    chat = await _chat()
    async with SessionLocal() as session:
        with pytest.raises(plugin_api.PluginConversationError, match="failed: 401"):
            await plugin_api.call_tool(session, chat.id, "workiq", "fetch")


async def test_recent_lines_carry_their_kind() -> None:
    chat = await _chat()
    async with SessionLocal() as session:
        await plugin_api.append_chat_message(
            session, chat.id, "user", "Météo ?", kind="jarvis.heard"
        )
        await plugin_api.append_chat_message(session, chat.id, "assistant", "Il fait beau.")
        lines = await plugin_api.recent_chat_messages(session, chat.id)
    assert [(x.content, x.kind) for x in lines] == [
        ("Météo ?", "jarvis.heard"),
        ("Il fait beau.", None),
    ]

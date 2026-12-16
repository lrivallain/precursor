"""What a voice plugin needs of plugin_api (#645): a delegated turn's text as it
streams, the tool servers it uses, a direct read-only tool call, line kinds."""

from __future__ import annotations

import asyncio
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
    assert len(heard) > 1
    assert answer.reply.strip() and answer.reply.strip() in "".join(heard)


async def test_a_failing_listener_does_not_stop_the_turn() -> None:
    chat = await _chat()

    calls: list[str] = []

    async def broken(text: str) -> None:
        calls.append(text)
        raise RuntimeError("the plugin's own bug")

    answer = await plugin_api.ask_assistant(chat.id, "Bonjour", on_text=broken)
    assert answer.reply
    assert len(calls) == 1  # told once, then left alone


async def test_model_prompt_is_read_but_the_prompt_is_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chat = await _chat()
    real = turn.snapshot_history
    overrides: list[Any] = []

    async def snapshot(*args: Any, **kwargs: Any) -> Any:
        overrides.append(kwargs.get("prompt_override"))
        return await real(*args, **kwargs)

    monkeypatch.setattr(turn, "snapshot_history", snapshot)
    await plugin_api.ask_assistant(chat.id, "Bonjour", model_prompt="Bonjour (réponds court)")
    assert overrides == ["Bonjour (réponds court)"]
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


async def test_one_server_name_is_not_taken_for_a_list() -> None:
    chat = await _chat()
    with pytest.raises(plugin_api.PluginConversationError, match="collection"):
        await plugin_api.ask_assistant(chat.id, "x", servers="workiq")


def _manager(
    result: Any,
    called: list[tuple[str, str, dict[str, Any]]],
    *,
    down: list[tuple[str, str]] | None = None,
    acquired_with: list[dict[str, Any]] | None = None,
    connected: list[Any] | None = None,
) -> Any:
    """A fake MCP manager: its cache (`get`) offers fetch as read-only; the
    connected server offers `connected` (by default the same, plus a mutating tool)."""
    cached = [_tool("fetch", read_only=True)]
    live = (
        connected if connected is not None else [*cached, _tool("delete_entity", read_only=False)]
    )

    class Active:
        unavailable: ClassVar[list[tuple[str, str]]] = down or []
        tools: ClassVar[list[Any]] = live

        async def call_tool(self, server: str, tool: str, args: dict[str, Any]) -> Any:
            called.append((server, tool, args))
            if isinstance(result, BaseException):
                raise result
            if callable(result):
                return await result()
            return result

    @contextlib.asynccontextmanager
    async def acquired(_names: list[str], **kw: Any) -> AsyncIterator[Any]:
        if acquired_with is not None:
            acquired_with.append(kw)
        yield Active()

    return SimpleNamespace(get=lambda name: SimpleNamespace(tools=cached), acquired=acquired)


def _tool(name: str, *, read_only: bool) -> Any:
    return SimpleNamespace(
        server="workiq", name=name, read_only=read_only, qualified_name=f"workiq__{name}"
    )


def _autonomous(monkeypatch: pytest.MonkeyPatch) -> None:
    """An autonomous approval policy, whatever the test database's default."""

    async def gate(_session: Any, _kind: str, _id: int) -> approvals.ApprovalGate:
        return approvals.ApprovalGate(policy=approvals.POLICY_AUTONOMOUS)

    monkeypatch.setattr(approvals, "build_gate", gate)


@pytest.fixture
def workiq(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, dict[str, Any]]]:
    called: list[tuple[str, str, dict[str, Any]]] = []
    ok = SimpleNamespace(content=[SimpleNamespace(text="9 réunions")], is_error=False)
    monkeypatch.setattr(plugin_tools, "get_mcp_client_manager", lambda: _manager(ok, called))

    async def enabled(_session: Any) -> dict[str, bool]:
        return {"workiq": True, "precursor": True, "off": False}

    monkeypatch.setattr(plugin_tools, "resolve_mcp_enabled", enabled)
    _autonomous(monkeypatch)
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
    await _enable_workiq(monkeypatch, _manager(failed, called))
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


async def _enable_workiq(monkeypatch: pytest.MonkeyPatch, manager: Any) -> None:
    monkeypatch.setattr(plugin_tools, "get_mcp_client_manager", lambda: manager)
    _autonomous(monkeypatch)

    async def enabled(_session: Any) -> dict[str, bool]:
        return {"workiq": True}

    monkeypatch.setattr(plugin_tools, "resolve_mcp_enabled", enabled)


async def test_call_tool_uses_the_turn_s_github_token(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[dict[str, Any]] = []
    ok = SimpleNamespace(content=[SimpleNamespace(text="ok")], is_error=False)
    await _enable_workiq(monkeypatch, _manager(ok, [], acquired_with=seen))

    async def token(_session: Any) -> str:
        return "gh-token"

    monkeypatch.setattr(plugin_tools, "resolve_github_token", token)
    chat = await _chat()
    async with SessionLocal() as session:
        await plugin_api.call_tool(session, chat.id, "workiq", "fetch")
    assert seen == [{"github_token": "gh-token"}]


@pytest.mark.parametrize(
    ("result", "down", "why"),
    [
        (RuntimeError("session is not running"), None, "could not run: session is not running"),
        (
            SimpleNamespace(content=[], is_error=False),
            [("workiq", "refused")],
            "unavailable: refused",
        ),
    ],
)
async def test_call_tool_turns_failures_into_plugin_errors(
    monkeypatch: pytest.MonkeyPatch, result: Any, down: Any, why: str
) -> None:
    await _enable_workiq(monkeypatch, _manager(result, [], down=down))
    chat = await _chat()
    async with SessionLocal() as session:
        with pytest.raises(plugin_api.PluginConversationError, match=why):
            await plugin_api.call_tool(session, chat.id, "workiq", "fetch")


async def test_call_tool_gives_up_after_its_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    async def slow() -> Any:
        await asyncio.sleep(5)

    await _enable_workiq(monkeypatch, _manager(slow, []))
    chat = await _chat()
    async with SessionLocal() as session:
        with pytest.raises(plugin_api.PluginConversationError, match="in time"):
            await plugin_api.call_tool(session, chat.id, "workiq", "fetch", timeout=0.2)


async def test_call_tool_refuses_arguments_that_are_not_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _enable_workiq(monkeypatch, _manager(SimpleNamespace(content=[]), []))
    chat = await _chat()
    async with SessionLocal() as session:
        with pytest.raises(plugin_api.PluginConversationError, match="JSON"):
            await plugin_api.call_tool(session, chat.id, "workiq", "fetch", {"x": object()})


@pytest.mark.parametrize(
    ("connected", "why"),
    [
        ([], "no tool"),  # gone from the connected server, though still cached
        ([_tool("fetch", read_only=False)], "may change data"),  # stale read-only cache
    ],
)
async def test_call_tool_trusts_the_connected_catalogue_not_the_cache(
    monkeypatch: pytest.MonkeyPatch, connected: list[Any], why: str
) -> None:
    called: list[Any] = []
    ok = SimpleNamespace(content=[SimpleNamespace(text="ok")], is_error=False)
    await _enable_workiq(monkeypatch, _manager(ok, called, connected=connected))
    chat = await _chat()
    async with SessionLocal() as session:
        with pytest.raises(plugin_api.PluginConversationError, match=why):
            await plugin_api.call_tool(session, chat.id, "workiq", "fetch")
    assert called == []


async def test_call_tool_finds_a_tool_the_cache_does_not_know_yet(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    called: list[Any] = []
    ok = SimpleNamespace(content=[SimpleNamespace(text="ok")], is_error=False)
    live = [_tool("fetch", read_only=True), _tool("retrieve", read_only=True)]
    await _enable_workiq(monkeypatch, _manager(ok, called, connected=live))
    chat = await _chat()
    async with SessionLocal() as session:
        assert await plugin_api.call_tool(session, chat.id, "workiq", "retrieve") == "ok"

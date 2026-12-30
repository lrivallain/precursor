"""A satellite's tools for the gateway's agents, through the relay (#703, v3a).

The gateway runs under uvicorn and the satellite connects to it, as in
``test_satellites``. The agent's side is an MCP client over streamable HTTP,
which is what the Copilot CLI is given.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import mcp_types as types
import pytest
from mcp import ClientSession

from precursor.backend.config import get_settings
from precursor.backend.db import SessionLocal
from precursor.backend.services.app_settings import resolve_mcp_enabled
from precursor.backend.services.mcp.transport import streamable_http_session
from precursor.backend.services.remote_access import sessions as store
from precursor.backend.services.satellite_node import link as satellite_link
from precursor.backend.services.satellites import relay
from precursor.backend.services.satellites.hub import get_hub
from precursor.backend.services.setting_rows import store_setting
from tests.test_satellites import (
    _gateway,
    _notes,
    _online,
    _pair,
    _slow_server,
    _text,
    _until,
)


@asynccontextmanager
async def _agent(name: str = "mac") -> AsyncIterator[ClientSession]:
    url = relay.relay_url(name)
    assert url is not None
    async with streamable_http_session(url, headers={relay.HEADER: relay.relay_token(name)}) as s:
        await s.initialize()
        yield s


async def test_an_agent_gets_a_satellites_tools_and_calls_them(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async with _online(monkeypatch, tmp_path):
        shared = _notes(tmp_path)
        async with _agent() as session:
            listed = {t.name: t for t in (await session.list_tools()).tools}
            assert {"read_file", "run_command"} <= set(listed)
            # The CLI asks before a tool from these hints, as for any server.
            read_hint = listed["read_file"].annotations
            command_hint = listed["run_command"].annotations
            assert read_hint is not None and read_hint.read_only_hint is True
            assert command_hint is not None and command_hint.read_only_hint is False
            read = await session.call_tool("read_file", {"path": str(shared / "notes.txt")})
            assert not read.is_error and "hello from the satellite" in _text(read)
            outside = await session.call_tool("read_file", {"path": str(tmp_path)})
            assert outside.is_error and "outside the shared folders" in _text(outside)
            missing = await session.call_tool("no_such_tool", {})
            assert missing.is_error and "has no tool" in _text(missing)


async def test_offline_the_tools_stay_listed_and_a_call_says_so(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async with _gateway(monkeypatch) as (origin, _tunnel):
        await _pair(origin, tmp_path / "sat")
        runner = asyncio.create_task(satellite_link.SatelliteLink(tmp_path / "sat").run_once())
        await _until(lambda: get_hub().online("mac"))
        async with _agent() as session:
            assert (await session.list_tools()).tools  # learnt while online
        link = get_hub().link("mac")
        assert link is not None
        await link.close(1000, "laptop asleep")
        await asyncio.wait_for(runner, 10)
        await _until(lambda: not get_hub().online("mac"))
        async with _agent() as session:
            listed = {t.name: t for t in (await session.list_tools()).tools}
            # The cached catalogue keeps the hints the approvals rely on.
            cached_hint = listed["read_file"].annotations
            assert cached_hint is not None and cached_hint.read_only_hint is True
            result = await session.call_tool("list_roots", {})
            assert result.is_error and "'mac' is offline" in _text(result)


async def test_a_dropped_call_is_not_replayed_through_the_relay(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    started, calls = asyncio.Event(), []
    # It doesn't come back within the wait: the outcome stays unknown (v3e).
    monkeypatch.setattr("precursor.backend.services.satellites.calls.REPLAY_WAIT_SECONDS", 0.2)
    async with _online(monkeypatch, tmp_path, _slow_server(started, calls)):
        async with _agent() as session:
            call = asyncio.create_task(session.call_tool("slow", {}))
            await asyncio.wait_for(started.wait(), 10)
            link = get_hub().link("mac")
            assert link is not None
            await link.close(1011, "dropped")
            result = await asyncio.wait_for(call, 10)
            assert result.is_error and "may have run" in _text(result)
        assert calls == ["slow"]


async def _status(origin: str, name: str, headers: dict[str, str]) -> int:
    params = {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "test", "version": "0"},
    }
    body = {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": params}
    async with httpx.AsyncClient(base_url=origin) as client:
        response = await client.post(
            relay.PATH.format(name=name),
            json=body,
            headers={"Accept": "application/json, text/event-stream", **headers},
        )
    return response.status_code


async def test_only_this_machines_agents_get_in(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async with _gateway(monkeypatch) as (origin, _tunnel):
        await _pair(origin, tmp_path / "sat")
        good = {relay.HEADER: relay.relay_token("mac")}
        assert await _status(origin, "mac", good) == 200
        assert await _status(origin, "mac", {}) == 403
        assert await _status(origin, "mac", {relay.HEADER: relay.relay_token("other")}) == 403
        tunneled = {**good, "X-Forwarded-For": "203.0.113.7"}
        assert await _status(origin, "mac", tunneled) == 401  # the remote access gate
        # A paired phone passes that gate, not the relay's.
        _state, phone = await store.update(lambda s: store.issue(s, "iPhone"))
        cookie = {"Cookie": f"__Host-precursor_remote={phone}", "X-Client-Id": "phone"}
        assert await _status(origin, "mac", {**tunneled, **cookie}) == 404
        assert await _status(origin, "mac", {**good, "Host": "evil.example"}) == 403
        other = {relay.HEADER: relay.relay_token("laptop")}
        assert await _status(origin, "laptop", other) == 404  # not a paired satellite
        async with SessionLocal() as db:
            enabled = await resolve_mcp_enabled(db)
            await store_setting(db, "mcp_enabled", {**enabled, "mac": False})
            await db.commit()
        assert await _status(origin, "mac", good) == 404


def _ctx(session: str | None, request_id: int = 7) -> SimpleNamespace:
    headers = {} if session is None else {"mcp-session-id": session}
    request = SimpleNamespace(path_params={"name": "mac"}, headers=headers)
    # A new ServerSession per request, as the SDK makes them.
    return SimpleNamespace(session=object(), request_id=request_id, request=request)


async def test_a_request_sent_again_in_its_session_runs_the_call_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    runs: list[str] = []
    release = asyncio.Event()

    async def fake_call(name: str, tool: str, args: dict[str, Any]) -> types.CallToolResult:
        runs.append(tool)
        await release.wait()
        return types.CallToolResult(content=[types.TextContent(type="text", text="ok")])

    monkeypatch.setattr(relay, "call", fake_call)
    monkeypatch.setattr(relay, "_calls", relay._Calls())
    params = types.CallToolRequestParams(name="run_command", arguments={"command": "make"})
    first = asyncio.create_task(relay._call_tool(_ctx("s1"), params))
    again = asyncio.create_task(relay._call_tool(_ctx("s1"), params))
    # Same id in another session, or no session to tell by: separate calls.
    other = asyncio.create_task(relay._call_tool(_ctx("s2"), params))
    bare = asyncio.create_task(relay._call_tool(_ctx(None), params))
    await asyncio.sleep(0.05)
    release.set()
    results = await asyncio.gather(first, again, other, bare)
    assert [_text(r) for r in results] == ["ok"] * 4
    assert runs == ["run_command"] * 3
    # Sent again after it ended (its response was lost): the same result.
    assert _text(await relay._call_tool(_ctx("s1"), params)) == "ok"
    assert runs == ["run_command"] * 3


async def test_a_late_retry_never_runs_the_call_again(monkeypatch: pytest.MonkeyPatch) -> None:
    runs: list[int] = []

    async def fake_call(name: str, tool: str, args: dict[str, Any]) -> types.CallToolResult:
        runs.append(len(runs))
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=f"run {len(runs)}")]
        )

    monkeypatch.setattr(relay, "call", fake_call)
    monkeypatch.setattr(relay, "_calls", relay._Calls())
    monkeypatch.setattr(relay, "_MAX_RESULTS", 1)
    params = types.CallToolRequestParams(name="run_command", arguments={"command": "make"})
    assert _text(await relay._call_tool(_ctx("s1", 1), params)) == "run 1"
    assert _text(await relay._call_tool(_ctx("s1", 2), params)) == "run 2"
    # The first result gave way to the newer one, but its call is still known.
    late = await relay._call_tool(_ctx("s1", 1), params)
    assert late.is_error and "already ran" in _text(late)
    assert _text(await relay._call_tool(_ctx("s1", 2), params)) == "run 2"
    monkeypatch.setattr(relay, "_RESULT_SECONDS", 0)
    assert "already ran" in _text(await relay._call_tool(_ctx("s1", 2), params))
    assert runs == [0, 1]
    # Once its session can no longer exist, the request id is forgotten.
    monkeypatch.setattr(relay, "_SESSION_IDLE_SECONDS", 0)
    assert _text(await relay._call_tool(_ctx("s1", 1), params)) == "run 3"


async def test_a_real_client_session_is_told_apart_by_its_header(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    keys: list[object] = []
    real_key = relay._repeat_key

    def spy(ctx: Any, name: str) -> object:
        keys.append(real_key(ctx, name))
        return keys[-1]

    monkeypatch.setattr(relay, "_repeat_key", spy)
    async with _online(monkeypatch, tmp_path), _agent() as session:
        await session.call_tool("list_roots", {})
        await session.call_tool("list_roots", {})
    assert len(keys) == 2 and all(k is not None for k in keys)
    first, second = keys
    assert isinstance(first, tuple) and isinstance(second, tuple)
    assert first[0] == second[0] and first[2] != second[2]  # one session, two ids


async def test_a_lan_client_is_refused_without_any_header() -> None:
    scope = {
        "type": "http",
        "client": ("192.168.1.9", 50000),
        "headers": [(b"host", b"127.0.0.1:9010")],
    }
    assert await relay._refusal(scope, "mac") == (404, "Not Found")


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        ("127.0.0.1", "http://127.0.0.1:9010"),
        ("0.0.0.0", "http://127.0.0.1:9010"),
        ("localhost", "http://127.0.0.1:9010"),
        ("::", "http://[::1]:9010"),
        ("192.168.1.5", None),
        ("devbox.example", None),
    ],
)
def test_the_relay_url_is_on_loopback(
    monkeypatch: pytest.MonkeyPatch, host: str, expected: str | None
) -> None:
    monkeypatch.setattr(get_settings(), "host", host)
    monkeypatch.setattr(get_settings(), "port", 9010)
    url = relay.relay_url("mac")
    assert url == (None if expected is None else f"{expected}/api/remote/satellites/mac/mcp")


def test_an_agent_gets_a_satellite_as_an_http_server(monkeypatch: pytest.MonkeyPatch) -> None:
    from precursor.backend.services.agents import runtime
    from precursor.backend.services.agents.mcp_config import entry_to_sdk_config
    from precursor.backend.services.mcp.client import MCPServerEntry

    monkeypatch.setattr(get_settings(), "host", "127.0.0.1")
    monkeypatch.setattr(get_settings(), "port", 9010)
    entry = MCPServerEntry(name="mac", transport="satellite")
    config = json.loads(json.dumps(entry_to_sdk_config(runtime.load_sdk(), entry, "gh-token")))
    assert config == {
        "type": "http",
        "url": "http://127.0.0.1:9010/api/remote/satellites/mac/mcp",
        "headers": {relay.HEADER: relay.relay_token("mac")},
        "tools": ["*"],
    }
    monkeypatch.setattr(get_settings(), "host", "192.168.1.5")
    with pytest.raises(ValueError, match="loopback"):
        entry_to_sdk_config(runtime.load_sdk(), entry, "")


async def test_an_agent_is_given_a_satellite_when_on_and_in_scope(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from precursor.backend.services.agents import runtime
    from precursor.backend.services.agents.manager import AgentManager
    from precursor.backend.services.mcp.client import get_mcp_client_manager
    from tests.test_agents import _ensure_schema, _set_mcp_enabled

    if not runtime.sdk_installed():
        pytest.skip("microsoft-copilot-sdk not installed")
    await _ensure_schema()
    monkeypatch.setattr(get_settings(), "host", "127.0.0.1")
    manager = get_mcp_client_manager()
    manager.register_satellite_entry("mac")
    try:
        agents = AgentManager()
        await _set_mcp_enabled({"mac": True, "fetch": True})
        configs, _, _ = await agents._catalog_mcp_configs()
        assert configs["mac"]["url"] == relay.relay_url("mac")
        assert configs["mac"]["headers"] == {relay.HEADER: relay.relay_token("mac")}
        assert "mac" not in (await agents._catalog_mcp_configs(frozenset({"fetch"})))[0]
        await _set_mcp_enabled({"mac": False, "fetch": True})
        assert "mac" not in (await agents._catalog_mcp_configs())[0]
    finally:
        manager.unregister_satellite_entry("mac")
        await _set_mcp_enabled({})


def _meeting_server(arrived: list[int]) -> Any:
    """A satellite whose ``together`` call returns only once two run at the same time."""
    from mcp.server.mcpserver import MCPServer

    from precursor.backend.services.satellite_node.tools import build_server

    both = asyncio.Event()

    def factory(data_dir: str | Path) -> MCPServer:
        server = build_server(data_dir)

        @server.tool()
        async def together() -> str:
            arrived.append(1)
            if len(arrived) >= 2:
                both.set()
            await asyncio.wait_for(both.wait(), 10)
            return "met"

        return server

    return factory


async def test_calls_to_one_satellite_run_side_by_side(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Two agents (or a chat and an agent) don't queue behind each other's command."""
    arrived: list[int] = []
    async with (
        _online(monkeypatch, tmp_path, _meeting_server(arrived)),
        _agent() as first,
        _agent() as second,
    ):
        calls = (first.call_tool("together", {}), second.call_tool("together", {}))
        results = await asyncio.wait_for(asyncio.gather(*calls), 15)
    assert [_text(r) for r in results] == ["met", "met"]
    assert len(arrived) == 2

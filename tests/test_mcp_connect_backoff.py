"""A server whose connect just failed is skipped by turns and retried in the background."""

from __future__ import annotations

import asyncio
import socket
import sys
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

import precursor.backend.services.mcp.client as client_mod
from precursor.backend.services.mcp.client import MCPClientManager, MCPToolDef
from precursor.backend.services.mcp.connect_backoff import (
    FIRST_WINDOW_SECONDS,
    MAX_WINDOW_SECONDS,
    ConnectBackoff,
)


def _tool(server: str, name: str = "ping") -> MCPToolDef:
    return MCPToolDef(
        server=server, name=name, description="", input_schema={"type": "object", "properties": {}}
    )


def _closed_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _broken_manager(hang_seconds: float) -> MCPClientManager:
    """Three servers that fail the ways seen in the field: hang then close, missing, refused."""
    manager = MCPClientManager()
    manager.register_user_entry(
        name="hangs",
        transport="stdio",
        command=sys.executable,
        args=["-c", f"import time; time.sleep({hang_seconds})"],
    )
    manager.register_user_entry(
        name="missing", transport="stdio", command="precursor-no-such-mcp-server"
    )
    manager.register_user_entry(
        name="refused", transport="streamable_http", url=f"http://127.0.0.1:{_closed_port()}/mcp"
    )
    return manager


class _Flaky:
    """A fake ``_open_transport`` that fails until ``healthy`` is set."""

    def __init__(self, manager: MCPClientManager) -> None:
        self.manager = manager
        self.healthy = False
        self.opens = 0
        manager._open_transport = self.open  # type: ignore[assignment]

    @asynccontextmanager
    async def open(self, name: str, *, github_token: str = ""):
        self.opens += 1
        entry = self.manager._servers[name]
        if not self.healthy:
            entry.backoff.record_failure("connection refused")
            raise RuntimeError("connection refused")
        tools = [_tool(name)]
        entry.tools = tools
        entry.backoff.clear()
        yield SimpleNamespace(), tools


# -- the record itself -------------------------------------------------------


def test_window_doubles_from_first_and_caps() -> None:
    backoff = ConnectBackoff()
    assert not backoff.failing and not backoff.due(now=0.0)
    windows = []
    for _ in range(12):
        backoff.record_failure("boom", now=0.0)
        windows.append(backoff.retry_at)
    assert windows[:3] == [FIRST_WINDOW_SECONDS, 2 * FIRST_WINDOW_SECONDS, 4 * FIRST_WINDOW_SECONDS]
    assert windows[-1] == MAX_WINDOW_SECONDS
    assert backoff.failing and backoff.error == "boom"
    assert not backoff.due(now=MAX_WINDOW_SECONDS - 1)
    assert backoff.due(now=MAX_WINDOW_SECONDS)


def test_clear_forgets_the_failure() -> None:
    backoff = ConnectBackoff()
    backoff.record_failure("", now=0.0)
    assert backoff.error == "connection failed"
    backoff.clear()
    assert not backoff.failing and backoff.failures == 0


# -- turns skip a failing server ----------------------------------------------


async def test_turn_after_a_failure_does_not_wait_for_broken_servers() -> None:
    """The reproduction of #643: real hanging, missing and refused servers."""
    manager = _broken_manager(hang_seconds=1.5)
    manager.get("hangs").tools = [_tool("hangs")]  # type: ignore[union-attr]
    names = ["hangs", "missing", "refused"]
    try:
        started = time.monotonic()
        first = await manager.acquire(names, advertise_cached=True)
        first_took = time.monotonic() - started
        assert {name for name, _ in first.unavailable} == set(names)
        assert first_took >= 1.0  # the hang was paid once

        started = time.monotonic()
        second = await manager.acquire(names, advertise_cached=True)
        assert time.monotonic() - started < 0.5
        assert {name for name, _ in second.unavailable} == set(names)
        assert dict(second.unavailable)["missing"]  # the last error, not a blank
        # The stored catalogue is still advertised, so a call connects on demand.
        assert second.advertised_from_cache == {"hangs"}
        assert second.tool_to_server["hangs__ping"] == ("hangs", "ping")
        assert all(manager.get(n).state == "error" for n in names)  # type: ignore[union-attr]
    finally:
        await manager.aclose()


async def test_retry_runs_in_the_background_and_the_next_turn_uses_it() -> None:
    manager = MCPClientManager()
    manager.register_user_entry(name="flaky", transport="stdio", command="x")
    flaky = _Flaky(manager)
    try:
        await manager.acquire(["flaky"])
        assert flaky.opens == 1

        await manager.acquire(["flaky"])  # inside its window: no attempt at all
        assert flaky.opens == 1

        flaky.healthy = True
        manager.get("flaky").backoff.retry_at = 0.0  # type: ignore[union-attr]
        skipped = await manager.acquire(["flaky"])
        # This turn still doesn't wait; the reconnect runs beside it.
        assert [name for name, _ in skipped.unavailable] == ["flaky"]
        await manager._workers["flaky"].wait_ready()
        assert flaky.opens == 2

        recovered = await manager.acquire(["flaky"])
        assert not recovered.unavailable
        assert "flaky__ping" in recovered.tool_to_server
        assert flaky.opens == 2  # the background session is reused
    finally:
        await manager.aclose()


async def test_failed_background_retry_widens_the_window(
    caplog: pytest.LogCaptureFixture,
) -> None:
    manager = MCPClientManager()
    entry = manager.register_user_entry(name="flaky", transport="stdio", command="x")
    flaky = _Flaky(manager)
    try:
        await manager.acquire(["flaky"])
        entry.backoff.retry_at = 0.0
        await manager.acquire(["flaky"])
        retry = manager._workers["flaky"]
        await asyncio.wait({retry._task})
        assert flaky.opens == 2
        assert entry.backoff.failures == 2
        assert not entry.backoff.due()

        # Only one retry at a time: an in-flight one is not doubled up.
        entry.backoff.retry_at = 0.0
        flaky.healthy = False
        await manager.acquire(["flaky"])
        await manager.acquire(["flaky"])
        await asyncio.sleep(0)
        assert flaky.opens == 3
    finally:
        await manager.aclose()
    assert "never retrieved" not in caplog.text


async def test_without_a_pool_the_turn_retries_itself_once_due(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    manager = MCPClientManager()
    entry = manager.register_user_entry(name="flaky", transport="stdio", command="x")
    flaky = _Flaky(manager)
    monkeypatch.setattr(client_mod, "get_settings", lambda: SimpleNamespace(mcp_idle_ttl_seconds=0))
    await manager.acquire(["flaky"])
    await manager.acquire(["flaky"])
    assert flaky.opens == 1
    flaky.healthy = True
    entry.backoff.retry_at = 0.0
    bundle = await manager.acquire(["flaky"])
    assert not bundle.unavailable and flaky.opens == 2
    await bundle.aclose()


async def test_retiring_a_server_lets_the_next_turn_try_it() -> None:
    manager = MCPClientManager()
    entry = manager.register_user_entry(name="flaky", transport="stdio", command="x")
    flaky = _Flaky(manager)
    try:
        await manager.acquire(["flaky"])
        flaky.healthy = True
        await manager.retire_worker("flaky")  # what saving its settings does
        bundle = await manager.acquire(["flaky"])
        assert not bundle.unavailable and flaky.opens == 2
        assert not entry.backoff.failing
    finally:
        await manager.aclose()


async def test_lazy_connect_on_a_tool_call_ignores_the_window() -> None:
    manager = MCPClientManager()
    manager.register_user_entry(name="flaky", transport="stdio", command="x")
    flaky = _Flaky(manager)
    try:
        await manager.acquire(["flaky"])
        flaky.healthy = True
        await manager.ensure_worker("flaky")
        assert flaky.opens == 2
        assert not manager.get("flaky").backoff.failing  # type: ignore[union-attr]
    finally:
        await manager.aclose()


# -- what _open_transport records ---------------------------------------------


class _Session:
    async def initialize(self) -> None:
        return None

    async def list_tools(self):
        return SimpleNamespace(
            tools=[
                SimpleNamespace(name="ping", description="", input_schema=None, annotations=None)
            ]
        )


async def test_a_session_that_drops_after_connecting_is_not_backed_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    @asynccontextmanager
    async def fake_http(url, *, headers=None, auth=None):
        yield _Session()

    monkeypatch.setattr(client_mod, "streamable_http_session", fake_http)
    manager = MCPClientManager()
    entry = manager.register_user_entry(name="web", transport="streamable_http", url="http://x/mcp")
    entry.backoff.record_failure("old failure")
    with pytest.raises(RuntimeError, match="dropped"):
        async with manager.open_session("web"):
            assert not entry.backoff.failing  # a successful connect clears it
            raise RuntimeError("dropped")
    assert entry.state == "error"
    assert not entry.backoff.failing


async def test_a_sign_in_failure_is_left_to_the_auth_machinery(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from precursor.backend.services.mcp.workiq_preview import WorkIQAuthRequiredError

    @asynccontextmanager
    async def needs_sign_in(url, *, headers=None, auth=None):
        raise WorkIQAuthRequiredError("Sign in again")
        yield  # pragma: no cover

    monkeypatch.setattr(client_mod, "streamable_http_session", needs_sign_in)
    manager = MCPClientManager()
    entry = manager.register_user_entry(name="web", transport="streamable_http", url="http://x/mcp")
    with pytest.raises(Exception):  # noqa: B017 - whichever wrapper the transport uses
        async with manager.open_session("web"):
            pass
    assert entry.state == "needs_auth"
    assert not entry.backoff.failing

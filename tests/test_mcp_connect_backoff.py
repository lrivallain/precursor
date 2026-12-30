"""A server whose connect just failed is skipped by turns and retried in the background."""

from __future__ import annotations

import asyncio
import gc
import socket
import sys
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

import precursor.backend.services.mcp.client as client_mod
import precursor.backend.services.mcp.session_open as session_open_mod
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


class _Session:
    async def initialize(self) -> None:
        return None

    async def list_tools(self):
        return SimpleNamespace(
            tools=[
                SimpleNamespace(name="ping", description="", input_schema=None, annotations=None)
            ]
        )


class _Flaky:
    """An HTTP server that refuses connects until ``healthy`` is set.

    Only the transport is faked: the real ``_open_transport`` records the
    failures and clears them.
    """

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.healthy = False
        self.opens = 0
        self.tokens: list[str] = []
        monkeypatch.setattr(session_open_mod, "streamable_http_session", self.open)
        self.manager = MCPClientManager()
        self.entry = self.manager.register_user_entry(
            name="flaky", transport="streamable_http", url="http://flaky/mcp"
        )

    @asynccontextmanager
    async def open(self, url, *, headers=None, auth=None, **_session_kwargs):
        self.opens += 1
        if not self.healthy:
            raise ConnectionRefusedError("connection refused")
        yield _Session()


@pytest.fixture
def flaky(monkeypatch: pytest.MonkeyPatch) -> _Flaky:
    return _Flaky(monkeypatch)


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


async def test_retry_runs_in_the_background_and_the_next_turn_uses_it(flaky: _Flaky) -> None:
    manager = flaky.manager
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
    flaky: _Flaky, caplog: pytest.LogCaptureFixture
) -> None:
    manager, entry = flaky.manager, flaky.entry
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
        await asyncio.wait({manager._workers["flaky"]._task})
        assert flaky.opens == 3
    finally:
        await manager.aclose()
    # asyncio reports an unretrieved failure when the future is collected.
    del retry
    gc.collect()
    assert "never retrieved" not in caplog.text


async def test_without_a_pool_the_turn_retries_itself_once_due(
    flaky: _Flaky, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager, entry = flaky.manager, flaky.entry
    monkeypatch.setattr(client_mod, "get_settings", lambda: SimpleNamespace(mcp_idle_ttl_seconds=0))
    await manager.acquire(["flaky"])
    await manager.acquire(["flaky"])
    assert flaky.opens == 1
    flaky.healthy = True
    entry.backoff.retry_at = 0.0
    bundle = await manager.acquire(["flaky"])
    assert not bundle.unavailable and flaky.opens == 2
    await bundle.aclose()


async def test_retiring_a_server_lets_the_next_turn_try_it(flaky: _Flaky) -> None:
    manager, entry = flaky.manager, flaky.entry
    try:
        await manager.acquire(["flaky"])
        flaky.healthy = True
        await manager.retire_worker("flaky")  # what saving its settings does
        bundle = await manager.acquire(["flaky"])
        assert not bundle.unavailable and flaky.opens == 2
        assert not entry.backoff.failing
    finally:
        await manager.aclose()


async def test_lazy_connect_on_a_tool_call_ignores_the_window(flaky: _Flaky) -> None:
    manager = flaky.manager
    try:
        await manager.acquire(["flaky"])
        flaky.healthy = True
        await manager.ensure_worker("flaky")
        assert flaky.opens == 2
        assert not manager.get("flaky").backoff.failing  # type: ignore[union-attr]
    finally:
        await manager.aclose()


async def test_a_new_github_token_is_tried_at_once(flaky: _Flaky) -> None:
    manager, entry = flaky.manager, flaky.entry
    entry.headers_provider = lambda token: {"Authorization": f"Bearer {token}"}
    try:
        await manager.acquire(["flaky"], github_token="expired")
        assert entry.backoff.failing and flaky.opens == 1
        await manager.acquire(["flaky"], github_token="expired")
        assert flaky.opens == 1

        flaky.healthy = True
        bundle = await manager.acquire(["flaky"], github_token="fresh")
        assert not bundle.unavailable and flaky.opens == 2
        assert not entry.backoff.failing
    finally:
        await manager.aclose()


async def test_a_live_pooled_session_is_used_despite_a_failed_probe(flaky: _Flaky) -> None:
    manager, entry = flaky.manager, flaky.entry
    flaky.healthy = True
    try:
        await manager.acquire(["flaky"])
        entry.backoff.record_failure("a one-shot probe failed")
        bundle = await manager.acquire(["flaky"])
        assert not bundle.unavailable and flaky.opens == 1
    finally:
        await manager.aclose()


@pytest.mark.parametrize(
    ("name", "reconfigure"),
    [
        ("playwright", lambda m: m.configure_playwright(browser="chromium", profile_dir="")),
        ("workiq", lambda m: m.configure_workiq_preview(False, auth_provider=None)),
        (
            "workiq-teams",
            lambda m: m.configure_agent365("workiq-teams", url="http://a/mcp", auth_provider=None),
        ),
    ],
)
def test_reconfiguring_a_built_in_forgets_its_failure(name, reconfigure) -> None:
    manager = MCPClientManager()
    entry = manager.get(name)
    assert entry is not None
    entry.backoff.record_failure("broken")
    reconfigure(manager)
    assert not entry.backoff.failing


async def test_static_headers_keep_the_backoff_whatever_the_token(flaky: _Flaky) -> None:
    manager, entry = flaky.manager, flaky.entry
    entry.headers_provider = lambda _token: {"X-Key": "static"}
    try:
        await manager.acquire(["flaky"], github_token="")
        await manager.acquire(["flaky"], github_token="gho_x")
        assert flaky.opens == 1
    finally:
        await manager.aclose()


# -- what _open_transport records ---------------------------------------------


async def test_a_session_that_drops_after_connecting_is_not_backed_off(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    @asynccontextmanager
    async def fake_http(url, *, headers=None, auth=None, **_session_kwargs):
        yield _Session()

    monkeypatch.setattr(session_open_mod, "streamable_http_session", fake_http)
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
    async def needs_sign_in(url, *, headers=None, auth=None, **_session_kwargs):
        raise WorkIQAuthRequiredError("Sign in again")
        yield  # pragma: no cover

    monkeypatch.setattr(session_open_mod, "streamable_http_session", needs_sign_in)
    manager = MCPClientManager()
    entry = manager.register_user_entry(name="web", transport="streamable_http", url="http://x/mcp")
    entry.backoff.record_failure("an earlier network failure")  # superseded by the sign-in
    with pytest.raises(Exception):  # noqa: B017 - whichever wrapper the transport uses
        async with manager.open_session("web"):
            pass
    assert entry.state == "needs_auth"
    assert not entry.backoff.failing

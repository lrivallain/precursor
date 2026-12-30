"""A satellite paired with a real gateway, end to end (ADR-0003, issue #701).

The gateway is ``create_app()`` under uvicorn on a loopback port; the
satellite is ``SatelliteLink`` connecting to it with ``websockets``. The
tunnel is faked: its address is the loopback origin, its connect token a
constant the satellite must receive in a ``token`` frame.
"""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from mcp.server.mcpserver import MCPServer
from websockets.asyncio.client import connect

from precursor.backend.clock import utcnow
from precursor.backend.db import init_db
from precursor.backend.services.mcp.client import get_mcp_client_manager
from precursor.backend.services.remote_access import sessions as store
from precursor.backend.services.satellite_node import config
from precursor.backend.services.satellite_node import link as satellite_link
from precursor.backend.services.satellite_node.tools import build_server
from precursor.backend.services.satellites import gateway_link, pairing_link
from precursor.backend.services.satellites.hub import (
    SatelliteCallLost,
    SatelliteOffline,
    get_hub,
)
from tests.test_mcp_sdk_v2 import _serve_app


class _FakeTunnel:
    def __init__(self, url: str) -> None:
        self.url = url
        self.tunnel_id = "fake-tunnel"
        self.token = "connect-1"

    async def connect_token(self) -> tuple[str, datetime]:
        return self.token, utcnow() + timedelta(hours=12)


async def _reset_remote_access(enabled: bool) -> None:
    def reset(state: store.RemoteAccessState) -> None:
        state.enabled = enabled
        state.sessions = []

    await store.update(reset)


async def _until(check: Callable[[], bool], timeout: float = 10.0) -> None:
    for _ in range(int(timeout / 0.05)):
        if check():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("condition never became true")


@asynccontextmanager
async def _gateway(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[tuple[str, _FakeTunnel]]:
    await init_db()
    await _reset_remote_access(True)
    async with _serve_app(monkeypatch) as (origin, _app):
        tunnel = _FakeTunnel(origin)
        monkeypatch.setattr("precursor.backend.routers.satellites.get_tunnel", lambda: tunnel)
        monkeypatch.setattr(
            "precursor.backend.services.remote_access.tunnel.get_tunnel", lambda: tunnel
        )
        try:
            yield origin, tunnel
        finally:
            for link in get_hub().links():
                await link.close(1000, "test over")
            # Off again, as other tests expect: the database is shared.
            await _reset_remote_access(False)
            manager = get_mcp_client_manager()
            for name in manager.satellite_names():
                manager.unregister_satellite_entry(name)


async def _pair(origin: str, data_dir: Path, name: str = "mac") -> config.SatelliteConfig:
    async with httpx.AsyncClient(base_url=origin) as client:
        minted = await client.post("/api/remote/satellites/pairing", json={"name": name})
    minted.raise_for_status()
    body = minted.json()
    assert body["commands"][-1].endswith(f'satellite pair "{body["link"]}"')
    link = pairing_link.parse(body["link"])
    token = await satellite_link.pair(link)
    cfg = config.SatelliteConfig(
        url=link.url,
        name=link.name,
        session_token=token,
        connect_token=link.token,
        tunnel_id=link.tunnel,
    )
    config.save(data_dir, cfg)
    return cfg


def _share(data_dir: Path, root: Path, **flags: bool) -> None:
    root.mkdir(exist_ok=True)
    (data_dir / "policy.json").write_text(json.dumps({"roots": [{"path": str(root), **flags}]}))


def _text(result: Any) -> str:
    return "".join(getattr(part, "text", "") for part in result.content)


def _notes(tmp_path: Path) -> Path:
    """Share ``tmp_path/shared`` read-only, with a ``notes.txt`` in it."""
    shared = tmp_path / "shared"
    _share(tmp_path / "sat", shared)
    (shared / "notes.txt").write_text("hello from the satellite")
    return shared


@asynccontextmanager
async def _online(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    factory: Callable[[str | Path], MCPServer] | None = None,
) -> AsyncIterator[str]:
    """A gateway with satellite ``mac`` paired and connected; yields its origin."""
    async with _gateway(monkeypatch) as (origin, _tunnel):
        await _pair(origin, tmp_path / "sat")
        extra = {} if factory is None else {"server_factory": factory}
        link = satellite_link.SatelliteLink(tmp_path / "sat", **extra)
        runner = asyncio.create_task(link.run_once())
        await _until(lambda: get_hub().online("mac"))
        try:
            yield origin
        finally:
            runner.cancel()


async def test_a_paired_satellite_serves_its_tools_within_its_policy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async with _online(monkeypatch, tmp_path):
        shared = _notes(tmp_path)
        manager = get_mcp_client_manager()
        bundle = await manager.acquire(["mac"])
        try:
            assert {"mac__read_file", "mac__run_command"} <= {
                t.qualified_name for t in bundle.tools
            }
            read = await bundle.call_tool("mac", "read_file", {"path": str(shared / "notes.txt")})
            assert "hello from the satellite" in _text(read)
            outside = await bundle.call_tool("mac", "read_file", {"path": str(tmp_path / "sat")})
            assert outside.is_error and "outside the shared folders" in _text(outside)
            denied = await bundle.call_tool(
                "mac", "write_file", {"path": str(shared / "new.txt"), "content": "x"}
            )
            assert denied.is_error and "Writing is off" in _text(denied)
            assert not (shared / "new.txt").exists()
        finally:
            await bundle.aclose()
        # The gateway handed over its connect token, so a long absence is survivable.
        await _until(
            lambda: (config.load(tmp_path / "sat") or _never()).connect_token == "connect-1"
        )


def _never() -> config.SatelliteConfig:
    raise AssertionError("no config")


async def test_an_offline_satellite_keeps_its_tools_and_says_so(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async with _gateway(monkeypatch) as (origin, _tunnel):
        await _pair(origin, tmp_path / "sat")
        manager = get_mcp_client_manager()
        assert manager.is_satellite("mac")
        bundle = await manager.acquire(["mac"])
        try:
            with pytest.raises(SatelliteOffline, match="'mac' is offline"):
                await bundle.call_tool("mac", "list_roots", {})
        finally:
            await bundle.aclose()


def _slow_server(started: asyncio.Event, calls: list[str]) -> Callable[[str | Path], MCPServer]:
    def factory(data_dir: str | Path) -> MCPServer:
        server = build_server(data_dir)

        @server.tool()
        async def slow() -> str:
            calls.append("slow")
            started.set()
            await asyncio.sleep(30)
            return "done"

        return server

    return factory


async def test_a_call_whose_connection_drops_is_never_replayed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    started, calls = asyncio.Event(), []
    # It doesn't come back within the wait: the outcome stays unknown (v3e).
    monkeypatch.setattr("precursor.backend.services.satellites.calls.REPLAY_WAIT_SECONDS", 0.2)
    async with _online(monkeypatch, tmp_path, _slow_server(started, calls)):
        bundle = await get_mcp_client_manager().acquire(["mac"])
        try:
            call = asyncio.create_task(bundle.call_tool("mac", "slow", {}))
            await asyncio.wait_for(started.wait(), 10)
            link = get_hub().link("mac")
            assert link is not None
            await link.close(1011, "dropped")
            with pytest.raises(SatelliteCallLost, match="may have run"):
                await asyncio.wait_for(call, 10)
            assert calls == ["slow"]
        finally:
            await bundle.aclose()


async def test_after_a_reconnect_a_call_goes_through_the_new_link(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    shared = tmp_path / "shared"
    async with _gateway(monkeypatch) as (origin, _tunnel):
        await _pair(origin, tmp_path / "sat")
        _share(tmp_path / "sat", shared)
        manager = get_mcp_client_manager()
        first = asyncio.create_task(satellite_link.SatelliteLink(tmp_path / "sat").run_once())
        await _until(lambda: get_hub().online("mac"))
        bundle = await manager.acquire(["mac"])
        try:
            assert not (await bundle.call_tool("mac", "list_roots", {})).is_error
            old = get_hub().link("mac")
            assert old is not None
            await old.close(1011, "wifi blip")
            await asyncio.wait_for(first, 10)
            await _until(lambda: not get_hub().online("mac"))
            second = asyncio.create_task(satellite_link.SatelliteLink(tmp_path / "sat").run_once())
            await _until(lambda: get_hub().online("mac"))
            # Not "outcome unknown": the old session went with its link.
            assert not (await bundle.call_tool("mac", "list_roots", {})).is_error
            second.cancel()
        finally:
            await bundle.aclose()


async def test_signing_out_a_satellite_closes_its_link_and_drops_its_tools(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(gateway_link, "WATCH_SECONDS", 0.2)
    async with _gateway(monkeypatch) as (origin, _tunnel):
        await _pair(origin, tmp_path / "sat")
        runner = asyncio.create_task(satellite_link.SatelliteLink(tmp_path / "sat").run_once())
        await _until(lambda: get_hub().online("mac"))
        async with httpx.AsyncClient(base_url=origin) as client:
            access = (await client.get("/api/remote/access")).json()
            [sat] = [s for s in access["sessions"] if s["kind"] == "satellite"]
            assert sat["label"] == "mac" and sat["online"] is True
            (await client.delete(f"/api/remote/sessions/{sat['id']}")).raise_for_status()
        with pytest.raises(satellite_link.SignedOut):
            await asyncio.wait_for(runner, 10)
        assert not get_hub().online("mac")
        assert not get_mcp_client_manager().is_satellite("mac")


async def test_a_new_connection_replaces_the_old_one(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async with _gateway(monkeypatch) as (origin, _tunnel):
        await _pair(origin, tmp_path / "sat")
        first = asyncio.create_task(satellite_link.SatelliteLink(tmp_path / "sat").run_once())
        await _until(lambda: get_hub().online("mac"))
        old = get_hub().link("mac")
        second = asyncio.create_task(satellite_link.SatelliteLink(tmp_path / "sat").run_once())
        await _until(lambda: get_hub().link("mac") not in (None, old))
        assert await asyncio.wait_for(first, 10) is True  # closed, would reconnect
        second.cancel()


async def test_a_connection_without_a_satellite_session_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _gateway(monkeypatch) as (origin, _tunnel):
        url = satellite_link.ws_url(origin)
        async with connect(url) as ws:
            await ws.wait_closed()
        assert ws.close_code == 4401
        # Through the tunnel too: the gate lets it reach the route, which says 4401
        # (a refused handshake would be a bare 403, retried for ever).
        async with connect(url, additional_headers={"X-Forwarded-For": "203.0.113.7"}) as ws:
            await ws.wait_closed()
        assert ws.close_code == 4401
        # A phone's session is not a satellite's either.
        _state, token = await store.update(lambda s: store.issue(s, "iPhone"))
        async with connect(
            url, additional_headers={"Cookie": f"__Host-precursor_remote={token}"}
        ) as ws:
            await ws.wait_closed()
        assert ws.close_code == 4401


async def test_a_used_pairing_code_does_not_pair_twice(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async with _gateway(monkeypatch) as (origin, _tunnel):
        async with httpx.AsyncClient(base_url=origin) as client:
            minted = await client.post("/api/remote/satellites/pairing", json={"name": "mac"})
        link = pairing_link.parse(minted.json()["link"])
        await satellite_link.pair(link)
        with pytest.raises(satellite_link.PairingFailed, match="expired or was already used"):
            await satellite_link.pair(link)
        # Nor does a phone code pair a satellite of that name.
        renamed = pairing_link.PairingLink(
            url=link.url, code=link.code, token=link.token, name="other"
        )
        with pytest.raises(satellite_link.PairingFailed):
            await satellite_link.pair(renamed)


async def test_a_pairing_link_needs_a_usable_name_and_dies_with_remote_access(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _gateway(monkeypatch) as (origin, _tunnel):
        async with httpx.AsyncClient(base_url=origin) as client:
            reserved = await client.post("/api/remote/satellites/pairing", json={"name": "tray"})
            assert reserved.status_code == 409
            minted = await client.post("/api/remote/satellites/pairing", json={"name": "mac"})
            link = pairing_link.parse(minted.json()["link"])
            (await client.put("/api/remote/access", json={"enabled": False})).raise_for_status()
            (await client.put("/api/remote/access", json={"enabled": True})).raise_for_status()
        with pytest.raises(satellite_link.PairingFailed, match="expired or was already used"):
            await satellite_link.pair(link)


async def test_the_gateway_shows_what_a_satellite_shares_read_only(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    shared = tmp_path / "shared"
    async with _gateway(monkeypatch) as (origin, _tunnel):
        await _pair(origin, tmp_path / "sat")
        async with httpx.AsyncClient(base_url=origin) as client:
            offline = (await client.get("/api/remote/satellites/mac/shares")).json()
            assert offline["online"] is False
            assert (await client.get("/api/remote/satellites/nope/shares")).status_code == 404
            _share(tmp_path / "sat", shared, write=True)
            runner = asyncio.create_task(satellite_link.SatelliteLink(tmp_path / "sat").run_once())
            await _until(lambda: get_hub().online("mac"))
            online = (await client.get("/api/remote/satellites/mac/shares")).json()
            runner.cancel()
    assert online["online"] is True and online["error"] is None
    [root] = online["roots"]
    assert (
        root["path"] == str(shared.resolve())
        and root["write"] is True
        and root["commands"] is False
    )

"""The dev tunnel manager and the Mobile access routes (issue #521, PR 2).

A fake ``devtunnel`` script on PATH stands in for Microsoft's CLI.
"""

from __future__ import annotations

import asyncio
import stat
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from precursor.backend.main import create_app
from precursor.backend.services.background_poll import BackgroundPoll
from precursor.backend.services.remote_access import devtunnel_cli as cli
from precursor.backend.services.remote_access import sessions as store
from precursor.backend.services.remote_access import tunnel as tunnel_mod
from precursor.backend.services.remote_access.pairing import pairing_codes
from precursor.backend.services.remote_access.tunnel import TunnelManager
from tests.support import set_app_setting

FAKE_CLI = """#!/bin/sh
state="$FAKE_DEVTUNNEL_DIR"
case "$1 $2" in
  "user show")
    [ -f "$state/signed_out" ] && { echo "Not logged in."; exit 1; }
    echo "Logged in as tester using Microsoft." ;;
  "port create") echo "ok" ;;
  "token "*) echo "Token: tok-123" ;;
  *)
    case "$1" in
      show) [ -f "$state/tunnel-$2" ] || { echo "Tunnel not found: $2"; exit 2; } ;;
      create) touch "$state/tunnel-$2"; echo "created $2" ;;
      host)
        echo "$2" >> "$state/hosted"
        echo "Hosting port: 8000"
        echo "Connect via browser: https://$2.euw.devtunnels.ms:8000, https://$2-8000.euw.devtunnels.ms"
        echo "Ready to accept connections for tunnel: $2.euw"
        exec sleep 600 ;;
    esac ;;
esac
"""


@pytest.fixture()
def fake_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    if sys.platform == "win32":
        pytest.skip("the fake devtunnel is a POSIX shell script")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    exe = bin_dir / "devtunnel"
    exe.write_text(FAKE_CLI)
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bin_dir}:/usr/bin:/bin")
    monkeypatch.setenv("FAKE_DEVTUNNEL_DIR", str(tmp_path))
    return tmp_path


@pytest.fixture(autouse=True)
def _reset() -> Iterator[None]:
    BackgroundPoll._instances.pop(TunnelManager, None)
    asyncio.run(set_app_setting(tunnel_mod.SETTING_KEY, {}))
    asyncio.run(set_app_setting(store.SETTING_KEY, {"enabled": False, "sessions": []}))
    pairing_codes.cancel()
    yield
    BackgroundPoll._instances.pop(TunnelManager, None)
    asyncio.run(set_app_setting(store.SETTING_KEY, {"enabled": False, "sessions": []}))


async def _until_active(manager: TunnelManager) -> None:
    for _ in range(100):
        if manager.state() == "active":
            return
        await asyncio.sleep(0.05)
    raise AssertionError(f"tunnel stuck in {manager.state()}")


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        # What the CLI prints on Windows: both forms, the port one second.
        (
            "Connect via browser: https://ab12.euw.devtunnels.ms:8000, https://ab12-8000.euw.devtunnels.ms",
            "https://ab12-8000.euw.devtunnels.ms",
        ),
        (
            "Connect via browser: https://ab12-8000.euw.devtunnels.ms/",
            "https://ab12-8000.euw.devtunnels.ms",
        ),
        ("Connect via browser: https://ab12-9000.euw.devtunnels.ms", None),
        ("Inspect network activity: https://ab12-8000-inspect.euw.devtunnels.ms", None),
    ],
)
def test_browser_url_picks_the_port_address(line: str, expected: str | None) -> None:
    assert tunnel_mod.browser_url(line, 8000) == expected


def test_missing_cli(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    assert TunnelManager().state() == "missing_cli"


async def test_signed_out(fake_cli: Path) -> None:
    (fake_cli / "signed_out").touch()
    manager = TunnelManager()
    await manager.open()
    assert manager.state() == "signed_out"


async def test_open_creates_a_tunnel_once_and_reports_its_url(fake_cli: Path) -> None:
    manager = TunnelManager()
    await manager.open()
    await _until_active(manager)
    assert manager.url is not None and manager.url.endswith("-8000.euw.devtunnels.ms")
    first = manager.url
    await manager.close()
    assert manager.state() == "stopped"
    # The id is kept: the address (and the phone's icon) survives a restart.
    await manager.open()
    await _until_active(manager)
    assert manager.url == first
    assert len(list(fake_cli.glob("tunnel-*"))) == 1
    await manager.close()


async def test_watchdog_restarts_after_two_failed_probes(
    fake_cli: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    manager = TunnelManager()
    await manager.open()
    await _until_active(manager)

    async def unreachable() -> bool:
        return False

    monkeypatch.setattr(manager, "probe", unreachable)
    await manager.run_once()
    assert (fake_cli / "hosted").read_text().count("\n") == 1
    await manager.run_once()
    await _until_active(manager)
    assert (fake_cli / "hosted").read_text().count("\n") == 2
    await manager.close()


async def test_watchdog_restarts_a_dead_host(fake_cli: Path) -> None:
    manager = TunnelManager()
    await manager.open()
    await _until_active(manager)
    assert manager._proc is not None
    manager._proc.kill()
    await manager._proc.wait()
    await manager.run_once()
    await _until_active(manager)
    assert (fake_cli / "hosted").read_text().count("\n") == 2
    await manager.close()


async def test_watchdog_does_nothing_once_closed(fake_cli: Path) -> None:
    manager = TunnelManager()
    await manager.open()
    await manager.close()
    await manager.run_once()
    assert manager.state() == "stopped"


def test_routes_start_the_tunnel_and_hand_out_a_qr_code(fake_cli: Path) -> None:
    with TestClient(create_app(), base_url="http://localhost") as client:
        assert client.get("/api/remote/tunnel").json()["state"] == "stopped"
        assert client.put("/api/remote/tunnel", json={"running": True}).status_code == 200
        # Starting the tunnel always turns pairing enforcement on.
        assert client.get("/api/remote/access").json()["enabled"] is True
        for _ in range(100):
            status = client.get("/api/remote/tunnel").json()
            if status["state"] == "active":
                break
            asyncio.run(asyncio.sleep(0.05))
        assert status["state"] == "active"
        code = client.post("/api/remote/pairing").json()
        assert code["url"].startswith(status["url"] + "/api/remote/pair?code=")
        # Standalone SVG: shown as an <img> data URI, which needs the namespace.
        assert code["qr_svg"].startswith("<svg")
        assert 'xmlns="http://www.w3.org/2000/svg"' in code["qr_svg"]
        stopped = client.put("/api/remote/tunnel", json={"running": False, "revoke_sessions": True})
        assert stopped.json()["state"] == "stopped"


def test_tunnel_routes_are_local_only(fake_cli: Path) -> None:
    tunnel = {"X-Forwarded-For": "203.0.113.7", "Host": "localhost"}
    with TestClient(create_app(), base_url="http://localhost") as client:
        assert client.get("/api/remote/tunnel", headers=tunnel).status_code == 404
        r = client.put("/api/remote/tunnel", json={"running": True}, headers=tunnel)
        assert r.status_code == 404


def test_health_is_open_to_the_watchdog() -> None:
    tunnel = {"X-Forwarded-For": "203.0.113.7"}
    with TestClient(create_app(), base_url="http://localhost") as client:
        client.put("/api/remote/access", json={"enabled": True})
        assert client.get("/api/remote/health", headers=tunnel).json() == {"ok": True}


# --- keeping the address: a tunnel is only replaced when it is really gone --


def _cli_answers(monkeypatch: pytest.MonkeyPatch, code: int, out: str) -> None:
    async def run(*args: str, timeout: float = 30.0) -> tuple[int, str]:
        return code, out

    monkeypatch.setattr(cli, "run", run)


@pytest.mark.parametrize(
    ("code", "out", "exists"),
    [
        (0, "Tunnel ID : precursor-ab12.euw", True),
        (2, "Tunnel not found: precursor-ab12", False),
        # A notice before the answer (stderr is merged in).
        (2, "A newer version of devtunnel is available.\nTunnel not found: precursor-ab12", False),
    ],
)
async def test_tunnel_exists_trusts_the_clis_answer(
    monkeypatch: pytest.MonkeyPatch, code: int, out: str, exists: bool
) -> None:
    _cli_answers(monkeypatch, code, out)
    assert await cli.tunnel_exists("precursor-ab12") is exists


@pytest.mark.parametrize("out", ["", "Error: The remote server could not be reached."])
async def test_any_other_failure_is_an_error_not_a_missing_tunnel(
    monkeypatch: pytest.MonkeyPatch, out: str
) -> None:
    _cli_answers(monkeypatch, 1, out)
    with pytest.raises(cli.DevTunnelError, match="Could not check the tunnel"):
        await cli.tunnel_exists("precursor-ab12")


def _fake_cli_calls(monkeypatch: pytest.MonkeyPatch, exists: bool | Exception) -> list[str]:
    """Stub the CLI up to ``host``; record the tunnels created."""
    created: list[str] = []

    async def signed_in() -> bool:
        return True

    async def tunnel_exists(tunnel_id: str) -> bool:
        if isinstance(exists, Exception):
            raise exists
        return exists

    async def create_tunnel() -> str:
        created.append(f"precursor-new{len(created)}")
        return created[-1]

    async def ensure_port(tunnel_id: str, port: int) -> None:
        return None

    async def spawn_host(tunnel_id: str) -> Any:
        raise cli.DevTunnelError("host not started in this test")

    monkeypatch.setattr(cli, "cli_path", lambda: "devtunnel")
    for name, fn in [
        ("signed_in", signed_in),
        ("tunnel_exists", tunnel_exists),
        ("create_tunnel", create_tunnel),
        ("ensure_port", ensure_port),
        ("spawn_host", spawn_host),
    ]:
        monkeypatch.setattr(cli, name, fn)
    return created


async def test_a_failed_check_keeps_the_saved_tunnel(monkeypatch: pytest.MonkeyPatch) -> None:
    await set_app_setting(tunnel_mod.SETTING_KEY, {"id": "precursor-old", "wanted": True})
    created = _fake_cli_calls(
        monkeypatch, cli.DevTunnelError("Could not check the tunnel: offline")
    )
    manager = TunnelManager()
    await manager.open()
    assert created == []
    assert (await tunnel_mod._load_saved())["id"] == "precursor-old"
    assert manager.state() == "error"
    assert manager.error is not None and "offline" in manager.error
    assert manager.replaced_at is None


async def test_a_gone_tunnel_is_replaced_and_the_date_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    await set_app_setting(tunnel_mod.SETTING_KEY, {"id": "precursor-old", "wanted": True})
    created = _fake_cli_calls(monkeypatch, exists=False)
    manager = TunnelManager()
    await manager.open()
    saved = await tunnel_mod._load_saved()
    assert created == ["precursor-new0"]
    assert saved["id"] == "precursor-new0"
    assert manager.replaced_at is not None
    assert saved["replaced_at"] == manager.replaced_at.isoformat()
    # Known again after a restart, for the devices paired on the old address.
    fresh = TunnelManager()
    _fake_cli_calls(monkeypatch, exists=True)
    await fresh.open()
    assert fresh.replaced_at == manager.replaced_at


async def test_the_first_tunnel_is_not_a_replacement(monkeypatch: pytest.MonkeyPatch) -> None:
    # No saved id: nothing to check, the tunnel is simply created.
    created = _fake_cli_calls(monkeypatch, exists=AssertionError("not checked"))
    manager = TunnelManager()
    await manager.open()
    assert created == ["precursor-new0"]
    assert manager.replaced_at is None


async def test_the_replacement_is_known_before_the_tunnel_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await set_app_setting(
        tunnel_mod.SETTING_KEY,
        {"id": "precursor-new0", "wanted": False, "replaced_at": "2026-12-10T08:00:00+00:00"},
    )
    manager = TunnelManager()
    await manager.start()
    try:
        assert manager.replaced_at is not None
        assert manager.replaced_at.isoformat() == "2026-12-10T08:00:00+00:00"
    finally:
        await manager.stop()


async def test_a_start_that_fails_is_retried_by_the_watchdog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Stopped before; the user starts it while dev tunnels can't be reached.
    await set_app_setting(tunnel_mod.SETTING_KEY, {"id": "precursor-old", "wanted": False})
    _fake_cli_calls(monkeypatch, cli.DevTunnelError("Could not check the tunnel: offline"))
    manager = TunnelManager()
    await manager.open()
    assert manager.state() == "error"
    assert (await tunnel_mod._load_saved())["wanted"] is True
    # Back online: the next watchdog tick tries again and reaches the host.
    _fake_cli_calls(monkeypatch, exists=True)
    retried: list[str] = []

    async def spawn_host(tunnel_id: str) -> Any:
        retried.append(tunnel_id)
        raise cli.DevTunnelError("host not started in this test")

    monkeypatch.setattr(cli, "spawn_host", spawn_host)
    await manager.run_once()
    assert retried == ["precursor-old"]

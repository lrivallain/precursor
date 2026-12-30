"""A satellite's shared folders in the gateway's Files (ADR-0003, issue #703, v3c).

A real gateway under uvicorn and a satellite linked to it, as in
``test_satellites``; the browser's side is plain HTTP on the new routes.
"""

from __future__ import annotations

import asyncio
import base64
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest

from precursor.backend.db import SessionLocal
from precursor.backend.services.app_settings import resolve_mcp_enabled
from precursor.backend.services.satellite_node import link as satellite_link
from precursor.backend.services.satellite_node.policy import Policy, PolicyError, Root
from precursor.backend.services.satellite_node.tools import _read_bytes
from precursor.backend.services.satellites import reading
from precursor.backend.services.satellites.hub import get_hub
from precursor.backend.services.setting_rows import store_setting
from tests.test_satellites import _gateway, _pair, _share, _until

BASE = "/api/satellite-files"
# The smallest PNG: one transparent pixel.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNkYAAAAAYAAjCB0C8AAAAASUVORK5CYII="
)


@pytest.fixture
async def gateway(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> AsyncIterator[tuple[httpx.AsyncClient, Path]]:
    """Satellite ``mac`` connected, sharing ``shared`` read only; a client of the gateway."""
    shared = tmp_path / "shared"
    async with _gateway(monkeypatch) as (origin, _tunnel):
        await _pair(origin, tmp_path / "sat")
        _share(tmp_path / "sat", shared)
        (shared / "notes.md").write_text("# Hello from the laptop", encoding="utf-8")
        (shared / "pixel.png").write_bytes(PNG)
        (shared / "page.html").write_text("<script>alert(1)</script>", encoding="utf-8")
        (shared / "sub").mkdir()
        sat = asyncio.create_task(satellite_link.SatelliteLink(tmp_path / "sat").run_once())
        await _until(lambda: get_hub().online("mac"))
        try:
            async with httpx.AsyncClient(base_url=origin) as client:
                yield client, shared
        finally:
            sat.cancel()


async def test_files_lists_the_satellite_and_browses_its_folders(
    gateway: tuple[httpx.AsyncClient, Path],
) -> None:
    client, shared = gateway
    assert (await client.get(BASE)).json() == [{"name": "mac", "online": True}]
    roots = (await client.get(BASE + "/mac/roots")).json()["roots"]
    assert roots == [{"path": str(shared.resolve()), "write": False, "commands": False}]
    listing = (await client.get(BASE + "/mac/list", params={"path": str(shared)})).json()
    assert {(e["name"], e["type"]) for e in listing["entries"]} == {
        ("notes.md", "file"),
        ("pixel.png", "file"),
        ("page.html", "file"),
        ("sub", "dir"),
    }
    text = (await client.get(BASE + "/mac/read", params={"path": str(shared / "notes.md")})).json()
    assert text["content"] == "# Hello from the laptop" and text["truncated"] is False


async def test_the_satellite_s_refusal_is_shown(gateway: tuple[httpx.AsyncClient, Path]) -> None:
    client, shared = gateway
    outside = await client.get(BASE + "/mac/read", params={"path": str(shared.parent)})
    assert outside.status_code == 403 and "outside the shared folders" in outside.json()["detail"]
    folder = await client.get(BASE + "/mac/read", params={"path": str(shared / "sub")})
    assert folder.status_code == 403 and "is not a file" in folder.json()["detail"]


async def test_a_file_s_bytes_never_run_with_the_gateway_s_origin(
    gateway: tuple[httpx.AsyncClient, Path],
) -> None:
    client, shared = gateway
    image = await client.get(BASE + "/mac/raw", params={"path": str(shared / "pixel.png")})
    assert image.content == PNG and image.headers["content-type"] == "image/png"
    assert image.headers["content-disposition"].startswith("inline")
    assert image.headers["x-content-type-options"] == "nosniff"
    assert "content-security-policy" not in image.headers
    page = await client.get(BASE + "/mac/raw", params={"path": str(shared / "page.html")})
    assert page.headers["content-security-policy"] == "sandbox"
    assert page.headers["content-disposition"].startswith("inline")
    saved = await client.get(
        BASE + "/mac/raw", params={"path": str(shared / "pixel.png"), "download": 1}
    )
    assert saved.headers["content-disposition"].startswith("attachment")
    assert saved.headers["content-security-policy"] == "sandbox"


async def test_offline_unknown_or_off_satellites(gateway: tuple[httpx.AsyncClient, Path]) -> None:
    client, shared = gateway
    assert (await client.get(BASE + "/laptop/list", params={"path": "/"})).status_code == 404
    link = get_hub().link("mac")
    assert link is not None
    await link.close(1000, "laptop asleep")
    await _until(lambda: not get_hub().online("mac"))
    assert (await client.get(BASE)).json() == [{"name": "mac", "online": False}]
    offline = await client.get(BASE + "/mac/list", params={"path": str(shared)})
    assert offline.status_code == 503 and "offline" in offline.json()["detail"]
    assert (await client.get(BASE + "/mac/roots")).status_code == 503
    async with SessionLocal() as db:
        enabled = await resolve_mcp_enabled(db)
        await store_setting(db, "mcp_enabled", {**enabled, "mac": False})
        await db.commit()
    assert (await client.get(BASE)).json() == []
    assert (await client.get(BASE + "/mac/list", params={"path": str(shared)})).status_code == 404


def test_read_bytes_stays_in_the_policy_and_its_limit(tmp_path: Path) -> None:
    (tmp_path / "big.bin").write_bytes(b"x" * 2000)
    policy = Policy(roots=(Root(path=tmp_path.resolve()),), max_read_bytes=1500)
    answer = _read_bytes(policy, str(tmp_path / "big.bin"), 0, None)
    assert len(base64.b64decode(answer["base64"])) == 1500 and answer["truncated"] is True
    part = _read_bytes(policy, str(tmp_path / "big.bin"), 1990, 100)
    assert base64.b64decode(part["base64"]) == b"x" * 10 and part["truncated"] is False
    with pytest.raises(PolicyError, match="outside the shared folders"):
        _read_bytes(policy, str(tmp_path.parent), 0, None)


async def test_only_read_tools_are_reachable_from_the_ui() -> None:
    with pytest.raises(ValueError, match="read-only"):
        await reading.read("mac", "run_command", {"command": "rm -rf /", "cwd": "/"})

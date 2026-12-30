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
    # No Copilot CLI said hello: it can't run agents (#703).
    assert (await client.get(BASE)).json() == [{"name": "mac", "online": True, "agents": False}]
    roots = (await client.get(BASE + "/mac/roots")).json()["roots"]
    flags = {"write": False, "commands": False, "agents": False}
    assert roots == [{"path": str(shared.resolve()), **flags}]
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
    assert page.headers["content-security-policy"].startswith("sandbox;")
    assert page.headers["content-disposition"].startswith("inline")
    saved = await client.get(
        BASE + "/mac/raw", params={"path": str(shared / "pixel.png"), "download": 1}
    )
    assert saved.headers["content-disposition"].startswith("attachment")
    assert saved.headers["content-security-policy"].startswith("sandbox;")


async def test_offline_unknown_or_off_satellites(gateway: tuple[httpx.AsyncClient, Path]) -> None:
    client, shared = gateway
    assert (await client.get(BASE + "/laptop/list", params={"path": "/"})).status_code == 404
    link = get_hub().link("mac")
    assert link is not None
    await link.close(1000, "laptop asleep")
    await _until(lambda: not get_hub().online("mac"))
    assert (await client.get(BASE)).json() == [{"name": "mac", "online": False, "agents": False}]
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


async def test_any_file_name_and_a_file_over_the_limit(
    gateway: tuple[httpx.AsyncClient, Path],
) -> None:
    client, shared = gateway
    name = "Capture d\u2019\u00e9cran 12.05.png"  # a curly apostrophe, as macOS names them
    (shared / name).write_bytes(PNG)
    shot = await client.get(BASE + "/mac/raw", params={"path": str(shared / name)})
    assert shot.status_code == 200 and shot.content == PNG
    disposition = shot.headers["content-disposition"]
    assert 'filename="Capture d_ecran 12.05.png"' not in disposition  # é is not ASCII either
    assert "filename*=UTF-8''Capture%20d%E2%80%99%C3%A9cran%2012.05.png" in disposition
    assert shot.headers["cross-origin-resource-policy"] == "same-origin"
    (shared / "drawing.svg").write_text("<svg xmlns='http://www.w3.org/2000/svg'/>")
    svg = await client.get(BASE + "/mac/raw", params={"path": str(shared / "drawing.svg")})
    assert svg.headers["content-security-policy"].startswith("sandbox;")
    # Over the read limit (1 MB by default): not shown cut, downloaded as a part.
    (shared / "big.png").write_bytes(PNG + b"\0" * 1_100_000)
    big = await client.get(BASE + "/mac/raw", params={"path": str(shared / "big.png")})
    assert big.status_code == 413 and "read limit" in big.json()["detail"]
    part = await client.get(
        BASE + "/mac/raw", params={"path": str(shared / "big.png"), "download": "true"}
    )
    assert part.status_code == 200 and len(part.content) == 1_000_000
    assert ".png.part" in part.headers["content-disposition"]


async def test_a_large_read_fits_the_link_once(
    gateway: tuple[httpx.AsyncClient, Path], tmp_path: Path
) -> None:
    """5 MB as base64 is under the 8 MB frame, sent once rather than twice."""
    import json

    client, shared = gateway
    policy = json.loads((tmp_path / "sat" / "policy.json").read_text())
    (tmp_path / "sat" / "policy.json").write_text(
        json.dumps({**policy, "max_read_bytes": 5_000_000})
    )
    (shared / "photo.png").write_bytes(PNG + b"\0" * 4_500_000)
    photo = await client.get(BASE + "/mac/raw", params={"path": str(shared / "photo.png")})
    assert photo.status_code == 200 and len(photo.content) == len(PNG) + 4_500_000
    # A text file too: read_file would send it twice, over the frame.
    (shared / "log.txt").write_text("x" * 4_500_000, encoding="utf-8")
    text = await client.get(BASE + "/mac/read", params={"path": str(shared / "log.txt")})
    assert text.status_code == 200 and len(text.json()["content"]) == 4_500_000


@pytest.mark.parametrize(
    ("raised", "code"),
    [
        (reading.ReadTimedOut("The satellite didn't answer in time; try again."), 504),
        (reading.ReadFailed("The satellite's answer was lost; try again."), 502),
        (reading.ReadRefused("/x is outside the shared folders"), 403),
    ],
)
async def test_failures_become_answers_the_page_shows(
    gateway: tuple[httpx.AsyncClient, Path],
    monkeypatch: pytest.MonkeyPatch,
    raised: Exception,
    code: int,
) -> None:
    client, shared = gateway

    async def fail(*_args: object, **_kwargs: object) -> object:
        raise raised

    monkeypatch.setattr(reading, "read", fail)
    answer = await client.get(BASE + "/mac/list", params={"path": str(shared)})
    assert answer.status_code == code and answer.json()["detail"] == str(raised)
    roots = await client.get(BASE + "/mac/roots")
    assert roots.status_code == code and roots.json()["detail"] == str(raised)


async def test_an_answer_over_any_satellite_s_limit_is_refused(
    gateway: tuple[httpx.AsyncClient, Path], monkeypatch: pytest.MonkeyPatch
) -> None:
    client, shared = gateway

    async def huge(*_args: object, **_kwargs: object) -> object:
        return {"path": "/x.png", "size": 9, "base64": "A" * 7_000_000, "truncated": False}

    monkeypatch.setattr(reading, "read", huge)
    answer = await client.get(BASE + "/mac/raw", params={"path": str(shared / "pixel.png")})
    assert answer.status_code == 502

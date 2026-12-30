"""A satellite's own area: on its own loopback socket, never relayed (ADR-0003 §16, #719)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest

from precursor.backend.services.satellite_node import config, policy
from precursor.backend.services.satellite_node.area import SatelliteArea
from precursor.backend.services.satellite_node.link import SatelliteLink
from precursor.backend.services.satellite_node.proxy import PROBE_PATH, SatelliteProxy

PORT = 9002
AREA = f"http://[::1]:{PORT}"
UI = f"http://127.0.0.1:{PORT}"
OWN = {"Origin": AREA, "X-Satellite-Area": "1"}


class _Gateway:
    """Records what reaches the gateway: the area must never get there."""

    def __init__(self) -> None:
        self.paths: list[str] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.paths.append(request.url.path)
        # Streamed, as a real gateway answers (the proxy relays it raw).
        return httpx.Response(200, stream=httpx.ByteStream(b"gateway"))


def _setup(tmp_path: Path) -> tuple[httpx.AsyncClient, _Gateway, SatelliteLink]:
    config.save(tmp_path, config.SatelliteConfig("https://gw.example", "mac", "s", "c"))
    link = SatelliteLink(tmp_path)
    gateway = _Gateway()
    proxy = SatelliteProxy(
        lambda: link.config,
        client=httpx.AsyncClient(transport=httpx.MockTransport(gateway.handler)),
        area=SatelliteArea(link, tmp_path, host="::1", port=PORT, ui_origin=UI),
        area_url=f"{AREA}/_satellite/",
    )
    client = httpx.AsyncClient(transport=httpx.ASGITransport(app=proxy, client=("127.0.0.1", 5000)))
    return client, gateway, link


def _on(origin: str, path: str) -> str:
    return f"{origin}{path}"


async def test_the_area_is_on_localhost_only_and_never_relayed(tmp_path: Path) -> None:
    client, gateway, _link = _setup(tmp_path)
    async with client:
        state = await client.get(_on(AREA, "/_satellite/api/state"))
        assert state.status_code == 200 and state.json()["name"] == "mac"
        # Framed only by itself and the gateway's UI on this machine (its Settings).
        assert state.headers["content-security-policy"] == f"frame-ancestors 'self' {UI}"
        assert "x-frame-options" not in state.headers
        assert state.json()["embeddable"] is True
        # The gateway's origin: the area's paths answer 404 here, not relayed.
        hidden = await client.get(_on(UI, "/_satellite/api/state"))
        assert hidden.status_code == 404
        # The area's socket outside the area goes to the gateway's origin.
        moved = await client.get(_on(AREA, "/topics/1?x=1"))
        assert moved.status_code == 302
        assert moved.headers["location"] == f"{UI}/topics/1?x=1"
        # So does `localhost` resolving to it: that name served the UI before.
        named = await client.get(
            _on(AREA, "/_satellite/api/state"), headers={"Host": f"localhost:{PORT}"}
        )
        assert named.status_code == 302
        relayed = await client.get(_on(UI, "/topics/1"))
        assert relayed.text == "gateway"
    assert gateway.paths == ["/topics/1"]


async def test_the_probe_says_where_the_area_is_and_nothing_more(tmp_path: Path) -> None:
    client, gateway, _link = _setup(tmp_path)
    async with client:
        probe = await client.get(_on(UI, PROBE_PATH))
    assert probe.json() == {"satellite": "mac", "area": f"{AREA}/_satellite/", "embeddable": True}
    assert gateway.paths == []


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": UI, "X-Satellite-Area": "1"},  # the gateway's page
        {"Origin": AREA},  # a form can't add the header
        {**OWN, "Sec-Fetch-Site": "cross-site"},
        # A tab left on localhost from before the area existed (gateway's code).
        {"Origin": f"http://localhost:{PORT}", "X-Satellite-Area": "1"},
    ],
)
async def test_only_the_areas_own_page_may_change_it(
    tmp_path: Path, headers: dict[str, str]
) -> None:
    client, _gateway, _link = _setup(tmp_path)
    async with client:
        reply = await client.post(_on(AREA, "/_satellite/api/pause"), headers=headers)
    assert reply.status_code == 403
    assert config.load(tmp_path).paused is False  # type: ignore[union-attr]


async def test_the_policy_is_saved_checked_and_shown_back(tmp_path: Path) -> None:
    client, _gateway, _link = _setup(tmp_path)
    shared = tmp_path / "shared"
    shared.mkdir()
    raw: dict[str, Any] = {"roots": [{"path": str(shared), "write": True, "commands": False}]}
    async with client:
        start = (await client.get(_on(AREA, "/_satellite/api/state"))).json()
        body = {"policy": raw, "version": start["policy_version"]}
        saved = await client.put(_on(AREA, "/_satellite/api/policy"), json=body, headers=OWN)
        assert saved.status_code == 200, saved.text
        assert saved.json()["policy"]["roots"][0]["write"] is True
        version = saved.json()["policy_version"]
        bad = await client.put(
            _on(AREA, "/_satellite/api/policy"),
            json={"policy": {"roots": [], "nope": 1}, "version": version},
            headers=OWN,
        )
        assert bad.status_code == 422 and "nope" in bad.json()["detail"]
        # Changed by hand since the page read it: the save is refused, not lost.
        policy.path_in(tmp_path).write_text(json.dumps({"roots": []}))
        stale = await client.put(
            _on(AREA, "/_satellite/api/policy"),
            json={"policy": raw, "version": version},
            headers=OWN,
        )
        assert stale.status_code == 409
        missing = await client.post(
            _on(AREA, "/_satellite/api/check-path"),
            json={"path": str(tmp_path / "x")},
            headers=OWN,
        )
        assert missing.json()["problem"] == "No folder at that path."
        ok = await client.post(
            _on(AREA, "/_satellite/api/check-path"), json={"path": str(shared)}, headers=OWN
        )
        assert ok.json()["problem"] is None
    assert policy.load(tmp_path).roots == ()  # the hand edit stood


async def test_a_broken_policy_file_comes_back_as_written_with_its_error(tmp_path: Path) -> None:
    client, _gateway, _link = _setup(tmp_path)
    policy.path_in(tmp_path).write_text(json.dumps({"roots": [{"path": "relative"}]}))
    async with client:
        state = (await client.get(_on(AREA, "/_satellite/api/state"))).json()
    assert state["policy"] == {"roots": [{"path": "relative"}]}
    assert "absolute" in state["policy_error"]


async def test_pausing_lasts_across_restarts_until_resumed(tmp_path: Path) -> None:
    client, _gateway, link = _setup(tmp_path)
    async with client:
        paused = await client.post(_on(AREA, "/_satellite/api/pause"), headers=OWN)
        assert paused.json()["paused"] is True
        assert SatelliteLink(tmp_path).paused  # a restart reads it back
        resumed = await client.post(_on(AREA, "/_satellite/api/resume"), headers=OWN)
        assert resumed.json()["paused"] is False
    assert not link.paused and config.load(tmp_path).paused is False  # type: ignore[union-attr]


async def test_a_service_worker_from_before_is_not_served_on_the_area(tmp_path: Path) -> None:
    client, gateway, _link = _setup(tmp_path)
    async with client:
        worker = await client.get(_on(AREA, "/sw.js"))
    assert worker.status_code == 404 and gateway.paths == []


async def test_a_pause_that_cant_be_saved_still_stops_sharing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client, _gateway, link = _setup(tmp_path)

    def full_disk(*_a: object, **_k: object) -> None:
        raise OSError("disk full")

    monkeypatch.setattr(config, "save", full_disk)
    async with client:
        reply = await client.post(_on(AREA, "/_satellite/api/pause"), headers=OWN)
        assert reply.status_code == 500 and "restart" in reply.json()["detail"]
        assert link.paused
        still = await client.post(_on(AREA, "/_satellite/api/resume"), headers=OWN)
        assert still.status_code == 500
    assert link.paused  # a resume that can't be saved leaves it paused


def test_the_manager_picker_only_answers_on_the_area(monkeypatch: pytest.MonkeyPatch) -> None:
    from precursor.backend.manager.sharing import FolderPicker

    picker = FolderPicker(f"{AREA}/_satellite/")
    assert "window" not in {n for n in dir(picker) if not n.startswith("_")}

    class Window:
        url = "http://127.0.0.1:9002/topics"

        def get_current_url(self) -> str:
            return self.url

        def create_file_dialog(self, _kind: object) -> list[str]:
            return ["/Users/me/x"]

    window = Window()
    picker._window = window
    import sys
    import types

    # Only for this test: other tests look for the real pywebview.
    monkeypatch.setitem(sys.modules, "webview", types.SimpleNamespace(FOLDER_DIALOG=20))
    assert picker.pick_folder() is None
    window.url = f"{AREA}/_satellite/"
    assert picker.pick_folder() == "/Users/me/x"


def test_the_policy_and_its_version_come_from_the_same_bytes(tmp_path: Path) -> None:
    raw = json.dumps({"roots": []})
    policy.path_in(tmp_path).write_text(raw)
    current, problem, version = policy.read_for_edit(tmp_path)
    assert current["roots"] == [] and problem is None
    assert version == policy.file_version(tmp_path) and version


def test_the_area_sends_to_the_ui_where_it_really_listens(tmp_path: Path) -> None:
    from precursor.backend.services.satellite_node.area import area_host_for, area_url, origin_of

    assert area_host_for("127.0.0.1") == "::1" and area_host_for("::1") == "127.0.0.1"
    assert origin_of("::1", 9002) == "http://[::1]:9002"
    assert area_url("127.0.0.1", 9002) == "http://127.0.0.1:9002/_satellite/"
    config.save(tmp_path, config.SatelliteConfig("https://gw.example", "mac", "s", "c"))
    area = SatelliteArea(
        SatelliteLink(tmp_path),
        tmp_path,
        host="127.0.0.1",
        port=9002,
        ui_origin=origin_of("::1", 9002),
    )
    assert area.state()["gateway_ui"] == "http://[::1]:9002/"


def test_with_the_ui_on_ipv6_the_area_is_not_framed() -> None:
    from precursor.backend.services.satellite_node.area import frame_policy

    # CSP can't name an IPv6 literal: refuse framing rather than allow everyone.
    assert frame_policy("http://[::1]:9002") == b"frame-ancestors 'self'"


async def test_a_page_opened_by_another_name_is_not_offered_the_frame(tmp_path: Path) -> None:
    client, _gateway, _link = _setup(tmp_path)
    async with client:
        named = await client.get(_on(UI, PROBE_PATH), headers={"Host": f"localhost:{PORT}"})
    # The area lets only the UI's own origin frame it: this page gets the link.
    assert named.json()["embeddable"] is False

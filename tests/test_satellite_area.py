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
from precursor.backend.services.satellite_node.local_api import SatelliteLocalApi
from precursor.backend.services.satellite_node.proxy import PROBE_PATH, SatelliteProxy
from precursor.backend.services.satellite_node.settings_service import SatelliteSettings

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
    settings = SatelliteSettings(link, tmp_path, ui_origin=UI)
    area = SatelliteArea(settings, host="::1", port=PORT)
    proxy = SatelliteProxy(
        lambda: link.config,
        client=httpx.AsyncClient(transport=httpx.MockTransport(gateway.handler)),
        area=area,
        area_url=f"{AREA}/_satellite/",
        local_api=SatelliteLocalApi(settings, area.confirm_url),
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
        # Nobody frames it, the gateway's UI included (#726).
        assert state.headers["content-security-policy"] == "frame-ancestors 'none'"
        assert state.headers["x-frame-options"] == "DENY"
        # Whoever opened the confirmation window keeps no handle on it.
        assert state.headers["cross-origin-opener-policy"] == "same-origin"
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
    assert probe.json() == {"satellite": "mac", "area": f"{AREA}/_satellite/"}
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
    shared = _shared(tmp_path)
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
    settings = SatelliteSettings(
        SatelliteLink(tmp_path), tmp_path, ui_origin=origin_of("::1", 9002)
    )
    assert settings.state()["gateway_ui"] == "http://[::1]:9002/"


# --- the native tab's API on the UI's origin (#726) -----------------------------------

UI_PAGE = {"Origin": UI, "X-Client-Id": "settings"}


async def _state(client: httpx.AsyncClient) -> dict[str, Any]:
    return (await client.get(_on(UI, "/_satellite-api/state"))).json()


async def _put(client: httpx.AsyncClient, raw: dict[str, Any], version: str) -> httpx.Response:
    return await client.put(
        _on(UI, "/_satellite-api/policy"), json={"policy": raw, "version": version}, headers=UI_PAGE
    )


def _shared(tmp_path: Path) -> Path:
    shared = tmp_path / "shared"
    shared.mkdir()
    return shared


async def _propose_share(
    client: httpx.AsyncClient, shared: Path, version: str, **rights: bool
) -> str:
    """Asks, from the UI, to share ``shared``: a widening, so it waits as a proposal."""
    raw = {"roots": [{"path": str(shared), **rights}]}
    return str((await _put(client, raw, version)).json()["proposal"])


async def test_the_ui_narrows_at_once_and_only_proposes_widening(tmp_path: Path) -> None:
    client, gateway, _link = _setup(tmp_path)
    shared = _shared(tmp_path)
    policy.save(tmp_path, {"roots": [{"path": str(shared), "write": True}]})
    async with client:
        start = await _state(client)
        narrowed = await _put(client, {"roots": [{"path": str(shared)}]}, start["policy_version"])
        assert (
            narrowed.status_code == 200 and narrowed.json()["policy"]["roots"][0]["write"] is False
        )
        widened = await _put(
            client,
            {"roots": [{"path": str(shared), "commands": True}]},
            narrowed.json()["policy_version"],
        )
        assert widened.status_code == 202
        body = widened.json()
        assert body["confirm_url"] == f"{AREA}/_satellite/confirm?p={body['proposal']}"
        # Nothing applied until the satellite's own page approves.
        assert policy.load(tmp_path).roots[0].commands is False
        status = await client.get(_on(UI, f"/_satellite-api/proposals/{body['proposal']}/status"))
        assert status.json()["status"] == "pending"
    assert gateway.paths == []


async def test_only_the_area_approves_a_proposal(tmp_path: Path) -> None:
    client, _gateway, _link = _setup(tmp_path)
    shared = _shared(tmp_path)
    async with client:
        start = await _state(client)
        proposed = (
            await _put(client, {"roots": [{"path": str(shared)}]}, start["policy_version"])
        ).json()
        pid = proposed["proposal"]
        # From the UI's origin: the area's routes aren't there, and its origin is refused.
        hidden = await client.post(
            _on(UI, f"/_satellite/api/proposals/{pid}/approve"), headers=UI_PAGE
        )
        assert hidden.status_code == 404
        forged = await client.post(
            _on(AREA, f"/_satellite/api/proposals/{pid}/approve"),
            headers={"Origin": UI, "X-Satellite-Area": "1"},
        )
        assert forged.status_code == 403
        shown = await client.get(_on(AREA, f"/_satellite/api/proposals/{pid}"))
        assert shown.json()["change"]["widening"] == [str(shared.resolve())]
        approved = await client.post(
            _on(AREA, f"/_satellite/api/proposals/{pid}/approve"), headers=OWN
        )
        assert approved.status_code == 200
        status = await client.get(_on(UI, f"/_satellite-api/proposals/{pid}/status"))
        assert status.json()["status"] == "approved"
    assert [str(r.path) for r in policy.load(tmp_path).roots] == [str(shared.resolve())]


async def test_a_rejected_or_stale_proposal_applies_nothing(tmp_path: Path) -> None:
    client, _gateway, _link = _setup(tmp_path)
    shared = _shared(tmp_path)
    async with client:
        version = (await _state(client))["policy_version"]
        first = await _propose_share(client, shared, version)
        rejected = await client.post(
            _on(AREA, f"/_satellite/api/proposals/{first}/reject"), headers=OWN
        )
        assert rejected.status_code == 200
        second = await _propose_share(client, shared, version)
        policy.path_in(tmp_path).write_text(json.dumps({"roots": []}))  # changed meanwhile
        stale = await client.post(
            _on(AREA, f"/_satellite/api/proposals/{second}/approve"), headers=OWN
        )
        assert stale.status_code == 409
    assert policy.load(tmp_path).roots == ()


async def test_a_new_proposal_replaces_the_one_waiting(tmp_path: Path) -> None:
    client, _gateway, _link = _setup(tmp_path)
    shared = _shared(tmp_path)
    async with client:
        version = (await _state(client))["policy_version"]
        first = await _propose_share(client, shared, version)
        await _propose_share(client, shared, version, write=True)
        gone = await client.get(_on(UI, f"/_satellite-api/proposals/{first}/status"))
    assert gone.json()["status"] == "gone"


async def test_the_ui_pauses_at_once_but_resuming_needs_approval(tmp_path: Path) -> None:
    client, _gateway, link = _setup(tmp_path)
    async with client:
        paused = await client.post(_on(UI, "/_satellite-api/pause"), headers=UI_PAGE)
        assert paused.status_code == 200 and link.paused
        resumed = await client.post(_on(UI, "/_satellite-api/resume"), headers=UI_PAGE)
        assert resumed.status_code == 202 and link.paused
        pid = resumed.json()["proposal"]
        await client.post(_on(AREA, f"/_satellite/api/proposals/{pid}/approve"), headers=OWN)
    assert not link.paused


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "https://evil.example", "X-Client-Id": "x"},
        {"Origin": UI},  # a form can't add the header
        {**UI_PAGE, "Sec-Fetch-Site": "cross-site"},
    ],
)
async def test_another_site_cannot_narrow_or_pause(tmp_path: Path, headers: dict[str, str]) -> None:
    client, _gateway, link = _setup(tmp_path)
    async with client:
        reply = await client.post(_on(UI, "/_satellite-api/pause"), headers=headers)
    assert reply.status_code in (403,) and not link.paused


async def test_without_its_own_page_a_satellite_refuses_to_widen(tmp_path: Path) -> None:
    client, _gateway, link = _setup(tmp_path)
    shared = _shared(tmp_path)
    settings = SatelliteSettings(link, tmp_path, ui_origin=UI)
    settings.approvals = False
    proxy = SatelliteProxy(
        lambda: link.config,
        local_api=SatelliteLocalApi(settings, lambda _id: None),
    )
    bare = httpx.AsyncClient(transport=httpx.ASGITransport(app=proxy, client=("127.0.0.1", 5000)))
    async with bare:
        version = (await _state(bare))["policy_version"]
        refused = await _put(bare, {"roots": [{"path": str(shared)}]}, version)
        probe = await bare.get(f"http://127.0.0.1:9002{PROBE_PATH}")
    assert refused.status_code == 409 and "policy.json" in refused.json()["detail"]
    # The tab still shows: it reads, narrows and pauses, with no page to approve in.
    assert probe.json() == {"satellite": "mac", "area": None}
    await client.aclose()


async def test_approving_saves_what_the_window_showed(tmp_path: Path) -> None:
    client, _gateway, _link = _setup(tmp_path)
    shared = _shared(tmp_path)
    async with client:
        version = (await _state(client))["policy_version"]
        raw = {"roots": [{"path": str(shared / ".." / "shared")}]}
        pid = (await _put(client, raw, version)).json()["proposal"]
        shown = (await client.get(_on(AREA, f"/_satellite/api/proposals/{pid}"))).json()
        await client.post(_on(AREA, f"/_satellite/api/proposals/{pid}/approve"), headers=OWN)
    saved = json.loads(policy.path_in(tmp_path).read_text())
    # Resolved when proposed, as shown: not resolved again at approval.
    assert saved["roots"][0]["path"] == str(shared.resolve())
    assert shown["change"]["paths"][0]["path"] == str(shared.resolve())


async def test_a_folder_swapped_for_a_link_while_waiting_is_refused(tmp_path: Path) -> None:
    client, _gateway, _link = _setup(tmp_path)
    shared = _shared(tmp_path)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    async with client:
        version = (await _state(client))["policy_version"]
        pid = await _propose_share(client, shared, version)
        shared.rmdir()
        try:
            shared.symlink_to(elsewhere, target_is_directory=True)
        except OSError:
            pytest.skip("no symlinks here")
        approved = await client.post(
            _on(AREA, f"/_satellite/api/proposals/{pid}/approve"), headers=OWN
        )
        status = await client.get(_on(UI, f"/_satellite-api/proposals/{pid}/status"))
    assert approved.status_code == 409
    assert status.json()["status"] == "rejected"
    assert policy.load(tmp_path).roots == ()

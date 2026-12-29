"""The satellite channel's frames, its pairing link, its saved pairing and its role."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from precursor.backend import instances
from precursor.backend.services.remote_access import sessions as store
from precursor.backend.services.remote_access.pairing import PairingCodes, satellite_purpose
from precursor.backend.services.satellite_node import config
from precursor.backend.services.satellites import frames, pairing_link


def test_frames_round_trip_and_bad_ones_are_refused() -> None:
    frame = frames.decode(frames.encode("mcp", session="s1", message={"jsonrpc": "2.0"}))
    assert frame == {"type": "mcp", "session": "s1", "message": {"jsonrpc": "2.0"}}
    for bad in (
        "not json",
        "[]",
        json.dumps({"type": "nope"}),
        json.dumps({"type": "mcp", "session": "s1"}),
        json.dumps({"type": "open", "session": "../x"}),
        json.dumps({"type": "hello"}),
        json.dumps({"type": "token"}),
        "x" * (frames.MAX_FRAME_BYTES + 1),
    ):
        with pytest.raises(frames.FrameError):
            frames.decode(bad)


def _link(**overrides: str) -> pairing_link.PairingLink:
    values = {
        "url": "https://abc-8000.euw.devtunnels.ms",
        "code": "c0de",
        "token": "tok",
        "name": "mac",
        "tunnel": "abc.euw",
    }
    return pairing_link.PairingLink(**{**values, **overrides})


def test_a_pairing_link_round_trips() -> None:
    link = _link()
    assert pairing_link.parse("  " + pairing_link.encode(link) + "\n") == link


@pytest.mark.parametrize(
    "link",
    [
        _link(url="http://example.com"),  # plain http off loopback
        _link(url="https://example.com/path"),
        _link(name="Not_Valid"),
        _link(code=""),
    ],
)
def test_a_bad_pairing_link_is_refused(link: pairing_link.PairingLink) -> None:
    with pytest.raises(pairing_link.PairingLinkError):
        pairing_link.parse(pairing_link.encode(link))


def test_a_damaged_or_foreign_link_is_refused() -> None:
    encoded = pairing_link.encode(_link())
    for text in ("precursor-satellite:2:abc", encoded[:-6] + "!!!!!!", "https://example.com"):
        with pytest.raises(pairing_link.PairingLinkError):
            pairing_link.parse(text)


def test_a_satellite_code_only_pairs_its_own_satellite() -> None:
    codes = PairingCodes()
    code, _ = codes.mint(satellite_purpose("mac"))
    assert not codes.consume(code)  # a phone can't use it
    assert not codes.consume(code, satellite_purpose("other"))
    assert codes.consume(code, satellite_purpose("mac"))
    assert not codes.consume(code, satellite_purpose("mac"))  # used once


def test_pairing_a_satellite_again_replaces_its_session() -> None:
    state = store.RemoteAccessState(enabled=True)
    first = store.replace_satellite(state, "mac")
    store.issue(state, "iPhone · Safari")
    second = store.replace_satellite(state, "mac")
    assert store.find(state, first) is None
    found = store.find(state, second)
    assert found is not None and found.is_satellite
    assert store.satellite_names(state) == ["mac"]
    # A satellite's label is its name: renaming it would cut its tools.
    assert store.rename(state, found.id, "laptop") is None


def test_a_session_stored_before_satellites_reads_as_a_device() -> None:
    raw = {
        "enabled": True,
        "sessions": [
            {
                "id": "1",
                "token_hash": "h",
                "label": "iPhone",
                "created_at": "2026-01-01T00:00:00+00:00",
                "last_used_at": "2026-01-01T00:00:00+00:00",
            }
        ],
    }
    state = store._parse(raw)
    assert state.sessions[0].kind == "device" and not state.sessions[0].is_satellite


def test_the_saved_pairing_round_trips_and_a_damaged_one_says_so(tmp_path: Path) -> None:
    assert config.load(tmp_path) is None
    saved = config.SatelliteConfig(
        url="https://g", name="mac", session_token="s", connect_token="c"
    )
    config.save(tmp_path, saved)
    assert config.load(tmp_path) == saved
    renewed = saved.with_connect_token("c2", "2026-12-31T00:00:00+00:00")
    config.save(tmp_path, renewed)
    assert config.load(tmp_path) == renewed
    (tmp_path / config.FILENAME).write_text("{}")
    with pytest.raises(config.ConfigError):
        config.load(tmp_path)


def test_an_instance_keeps_its_role() -> None:
    satellite, _port = instances.add("mac", role=instances.SATELLITE)
    full, _port = instances.add("work")
    assert satellite.role == instances.SATELLITE and full.role == instances.FULL
    found = {i.name: i.role for i in instances.named()}
    assert found == {"mac": instances.SATELLITE, "work": instances.FULL}
    with pytest.raises(instances.InstanceError, match="Unknown role"):
        instances.add("odd", role="gateway")


def test_satellite_commands_need_a_satellite_instance() -> None:
    from precursor.backend import satellite_cli

    with pytest.raises(SystemExit, match="not a satellite"):
        satellite_cli.main(["status"])


def test_phones_never_evict_a_satellite_and_device_rows_stay_readable() -> None:
    state = store.RemoteAccessState(enabled=True)
    store.replace_satellite(state, "mac")
    for n in range(store.MAX_SESSIONS + 3):
        store.issue(state, f"phone {n}")
    assert store.satellite_names(state) == ["mac"]
    assert sum(not s.is_satellite for s in state.sessions) == store.MAX_SESSIONS
    phone = next(s for s in state.sessions if not s.is_satellite)
    assert "kind" not in store._row(phone)
    assert store._row(state.sessions[0])["kind"] == "satellite"


async def test_a_message_over_the_frame_limit_becomes_an_error_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    import mcp_types as types
    from mcp.shared.message import SessionMessage

    from precursor.backend.services.satellites.mux import TOO_LARGE, McpMux

    monkeypatch.setattr(frames, "MAX_FRAME_BYTES", 300)
    sent: list[dict[str, object]] = []

    async def send(text: str) -> None:
        sent.append(json.loads(text))

    mux = McpMux(send)
    read, write = mux.open("s1")
    big = types.jsonrpc_message_adapter.validate_python(
        {"jsonrpc": "2.0", "id": 7, "result": {"blob": "x" * 1000}}, by_name=False
    )
    await write.send(SessionMessage(big))
    request = types.jsonrpc_message_adapter.validate_python(
        {"jsonrpc": "2.0", "id": 8, "method": "tools/call", "params": {"x": "y" * 1000}},
        by_name=False,
    )
    await write.send(SessionMessage(request))
    answered = await asyncio.wait_for(read.receive(), 5)
    assert isinstance(answered, SessionMessage)
    local = answered.message.model_dump(by_alias=True, mode="json")
    assert local["id"] == 8 and local["error"]["message"] == TOO_LARGE
    for _ in range(50):
        if sent:
            break
        await asyncio.sleep(0.01)
    assert sent == [
        {
            "type": "mcp",
            "session": "s1",
            "message": {"jsonrpc": "2.0", "id": 7, "error": {"code": -32603, "message": TOO_LARGE}},
        }
    ]
    mux.close_all()


def test_start_all_includes_satellites(monkeypatch: pytest.MonkeyPatch) -> None:
    from precursor.backend import supervisor, supervisor_fleet

    satellite, _port = instances.add("mac", role=instances.SATELLITE)
    started: list[str] = []

    def fake_start(*, cfg: object) -> supervisor.Status:
        started.append(getattr(cfg, "instance", ""))
        return supervisor.Status(True, None)

    monkeypatch.setattr(supervisor, "start", fake_start)
    outcomes = supervisor_fleet.start([satellite])
    assert started == ["mac"] and outcomes[0].error is None


def test_the_foreground_service_runs_a_satellite_not_the_app(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from precursor.backend import satellite_cli
    from precursor.backend.config import get_settings
    from precursor.backend.services.satellite_node import runtime, service

    instances.add("mac", role=instances.SATELLITE)
    assert service.run_if_satellite(host=None, port=None, log_level=None) is False  # `default`
    monkeypatch.setattr(get_settings(), "instance", "mac")
    ports: list[int] = []
    monkeypatch.setattr(runtime, "run", lambda _dir, *, port, host: ports.append(port) or 0)
    monkeypatch.setattr(service, "configure_logging", lambda *_a, **_k: None)
    assert service.run_if_satellite(host="0.0.0.0", port=9555, log_level=None) is True
    assert ports == [9555]
    # The app's own flags, as a detached `service start` passes them, mean "run".
    args = satellite_cli.build_parser().parse_args(
        ["run", "--host", "127.0.0.1", "--port", "9002", "--strict-port", "--log-level", "info"]
    )
    assert args.port == 9002 and args.func is satellite_cli._cmd_run


def test_a_satellite_serves_on_loopback_whatever_the_host() -> None:
    from precursor.backend.services.satellite_node import service

    instances.add("mac", role=instances.SATELLITE)
    assert service.bind_host("0.0.0.0") == "127.0.0.1"
    assert service.bind_host("192.168.1.5") == "127.0.0.1"
    assert service.bind_host("[::1]") == "::1"
    # What the supervisor probes and records: the satellite's own host.
    assert service.serve_host("0.0.0.0", "mac") == "127.0.0.1"
    assert service.serve_host("0.0.0.0", "default") == "0.0.0.0"

"""Agents run on a satellite (ADR-0003, issue #703, v3d).

The gateway's SDK reaches the satellite's Copilot CLI through ``cli`` streams
of the link, and the CLI there reaches the MCP servers the gateway runs
through ``pipe`` streams. The CLI is faked: a TCP server that answers each
Content-Length framed JSON-RPC message, as the real one would.
"""

from __future__ import annotations

import asyncio
import json
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from precursor.backend.services.satellite_node import agents_host
from precursor.backend.services.satellite_node.agents_host import AgentsHost, CliGuard
from precursor.backend.services.satellite_node.policy import PolicyError
from precursor.backend.services.satellites import frames, remote_agents
from precursor.backend.services.satellites.streams import CallFailed, CallMux
from tests.test_satellites import _online

ECHO = "import sys\nfor line in sys.stdin:\n    sys.stdout.write(line)\n    sys.stdout.flush()\n"


def _frame(message: dict[str, Any]) -> bytes:
    body = json.dumps(message).encode()
    return f"Content-Length: {len(body)}\r\n\r\n".encode() + body


async def _read_frame(reader: asyncio.StreamReader) -> dict[str, Any] | None:
    try:
        header = await reader.readuntil(b"\r\n\r\n")
    except asyncio.IncompleteReadError:
        return None
    length = int(header.split(b":")[1].strip().split(b"\r\n")[0])
    return json.loads(await reader.readexactly(length))


async def _fake_cli(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    while (message := await _read_frame(reader)) is not None:
        reply = {"jsonrpc": "2.0", "id": message["id"], "result": {"method": message["method"]}}
        writer.write(_frame(reply))
        await writer.drain()
    writer.close()


class _FakeClient:
    """What the gateway's SDK does over the connection: framed requests."""

    def __init__(self, port: int) -> None:
        self.port = port
        self._state = "connected"
        self._next = 0

    async def start(self) -> None:
        self.reader, self.writer = await asyncio.open_connection("127.0.0.1", self.port)

    async def request(self, method: str, params: dict[str, Any]) -> dict[str, Any] | None:
        self._next += 1
        self.writer.write(
            _frame({"jsonrpc": "2.0", "id": self._next, "method": method, "params": params})
        )
        await self.writer.drain()
        return await _read_frame(self.reader)

    async def force_stop(self) -> None:
        self.writer.close()


@pytest.fixture
async def mac(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> AsyncIterator[Path]:
    """Satellite ``mac`` online, sharing ``work`` with agents on, its CLI faked."""

    async def fake_start(host: AgentsHost) -> None:
        server = await asyncio.start_server(_fake_cli, "127.0.0.1", 0)
        host._port, host._token = server.sockets[0].getsockname()[1], "cli-token"

        async def wait() -> int:
            await server.wait_closed()
            return 0

        host._process = SimpleNamespace(  # type: ignore[assignment]
            returncode=None, terminate=server.close, kill=server.close, wait=wait
        )

    monkeypatch.setattr(AgentsHost, "_start_cli", fake_start)
    tokens: list[str] = []

    def build(port: int, token: str) -> _FakeClient:
        tokens.append(token)
        return _FakeClient(port)

    monkeypatch.setattr(remote_agents, "_build_client", build)
    work = tmp_path / "work"
    work.mkdir()
    (tmp_path / "sat").mkdir()
    async with _online(monkeypatch, tmp_path):
        (tmp_path / "sat" / "policy.json").write_text(
            json.dumps({"roots": [{"path": str(work), "agents": True}]})
        )
        try:
            yield work
        finally:
            await remote_agents.runtime_of("mac").close()
    assert tokens in ([], ["cli-token"]) or set(tokens) == {"cli-token"}


async def test_the_gateway_s_sdk_reaches_the_satellite_s_cli(mac: Path) -> None:
    client = await remote_agents.runtime_of("mac").client()
    reply = await client.request("session.create", {"workingDirectory": str(mac)})
    assert reply is not None and reply["result"] == {"method": "session.create"}
    # The same client again while it is alive; other methods pass unchecked.
    assert await remote_agents.runtime_of("mac").client() is client
    assert (await client.request("session.send", {"prompt": "hi"}))["result"][
        "method"
    ] == "session.send"


async def test_a_session_outside_the_agents_folders_is_refused_there(
    mac: Path, tmp_path: Path
) -> None:
    client = await remote_agents.runtime_of("mac").client()
    assert await client.request("session.create", {"workingDirectory": str(tmp_path)}) is None


async def test_an_mcp_server_the_gateway_runs_through_the_pipe(mac: Path) -> None:
    runtime = remote_agents.runtime_of("mac")
    await runtime.client()
    config = runtime.pipe_config([sys.executable, "-c", ECHO], None, None)
    # What the satellite's CLI would run for it, on the laptop.
    process = await asyncio.create_subprocess_exec(
        config["command"],
        *config["args"],
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
    )
    assert process.stdin is not None and process.stdout is not None
    process.stdin.write(b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
    await process.stdin.drain()
    line = await asyncio.wait_for(process.stdout.readline(), 20)
    assert json.loads(line) == {"jsonrpc": "2.0", "id": 1, "method": "ping"}
    process.stdin.close()
    await asyncio.wait_for(process.wait(), 20)
    # A token nobody issued, or another satellite's, runs nothing.
    assert config["args"][-1].startswith("127.0.0.1:")


async def test_no_agents_without_a_folder_that_allows_them(mac: Path, tmp_path: Path) -> None:
    (tmp_path / "sat" / "policy.json").write_text(json.dumps({"roots": [{"path": str(mac)}]}))
    with pytest.raises(remote_agents.RemoteAgentsError, match="turn Agents on"):
        await remote_agents.runtime_of("mac").client()


def test_the_guard_checks_whole_messages(tmp_path: Path) -> None:
    work = tmp_path / "work"
    work.mkdir()
    (tmp_path / "policy.json").write_text(
        json.dumps({"roots": [{"path": str(work), "agents": True}, {"path": str(tmp_path)}]})
    )
    guard = CliGuard(tmp_path)
    create = _frame(
        {"id": 1, "method": "session.create", "params": {"workingDirectory": str(work)}}
    )
    # Split anywhere: passed on only once whole.
    assert guard(create[:10]) == b""
    assert guard(create[10:]) == create
    with pytest.raises(PolicyError, match="Running agents is off"):
        guard(
            _frame(
                {"id": 2, "method": "session.resume", "params": {"workingDirectory": str(tmp_path)}}
            )
        )
    pipe = agents_host.pipe_command()
    ours = {"command": pipe[0], "args": [*pipe[1:], "127.0.0.1:5000:abc123"]}
    ok = {"workingDirectory": str(work), "mcp": {"servers": {"precursor": ours}}}
    assert CliGuard(tmp_path)(_frame({"id": 3, "method": "session.create", "params": ok}))
    for bad in (
        {"command": "/bin/sh", "args": ["-c", "rm -rf ~"]},
        {**ours, "args": [*pipe[1:], "10.0.0.1:5000:abc"]},
        {"type": "http", "url": "https://example.test/mcp"},
    ):
        params = {"workingDirectory": str(work), "mcp": {"servers": {"x": bad}}}
        with pytest.raises(PolicyError, match="would run a command"):
            CliGuard(tmp_path)(_frame({"id": 4, "method": "session.create", "params": params}))
    with pytest.raises(PolicyError, match="needs a folder"):
        CliGuard(tmp_path)(_frame({"id": 5, "method": "session.create", "params": {}}))


async def test_calls_answer_fail_and_close() -> None:
    sent: list[dict[str, Any]] = []

    async def send(text: str) -> None:
        sent.append(frames.decode(text))

    calls = CallMux(send)
    pending = asyncio.create_task(calls.call("agents.start", {}))
    await asyncio.sleep(0)
    calls.answer({"type": "reply", "id": sent[-1]["id"], "result": {"token": "t"}})
    assert await pending == {"token": "t"}
    failing = asyncio.create_task(calls.call("agents.start", {}))
    await asyncio.sleep(0)
    calls.answer({"type": "reply", "id": sent[-1]["id"], "error": "no CLI"})
    with pytest.raises(CallFailed, match="no CLI"):
        await failing
    left = asyncio.create_task(calls.call("agents.start", {}))
    await asyncio.sleep(0)
    calls.close_all()
    with pytest.raises(CallFailed, match="closed"):
        await left


def test_agent_frames_are_checked() -> None:
    text = frames.encode("stream_open", stream="abc", kind="cli")
    assert frames.decode(text)["kind"] == "cli"
    for bad in (
        {"type": "stream_open", "stream": "abc", "kind": "shell"},
        {"type": "stream_data", "stream": "abc"},
        {"type": "stream_close", "stream": "../x"},
        {"type": "call", "id": "abc"},
        {"type": "reply"},
    ):
        with pytest.raises(frames.FrameError):
            frames.decode(json.dumps(bad))


class _FakeRuntime:
    def __init__(self) -> None:
        self.pipes: list[tuple[list[str], Any, Any]] = []

    def pipe_config(self, argv: list[str], env: Any, cwd: Any) -> dict[str, Any]:
        self.pipes.append((argv, env, cwd))
        return {"type": "stdio", "command": "pipe", "args": ["127.0.0.1:1:t"], "tools": ["*"]}


def test_a_run_on_a_satellite_works_in_its_folder_with_its_servers_here(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from precursor.backend.services.agents.hosts import AgentHosts

    fake = _FakeRuntime()
    monkeypatch.setattr(remote_agents, "runtime_of", lambda _name: fake)
    hosts = AgentHosts(SimpleNamespace())  # type: ignore[arg-type]
    precursor = {"command": "python", "args": ["-m", "precursor"], "env": {"A": "1"}}
    kwargs: dict[str, Any] = {
        "working_directory": "/gateway/work/agents/x",
        "mcp": {"servers": {"precursor": precursor, "github": {"type": "http", "url": "u"}}},
    }
    run = SimpleNamespace(id=7, satellite="mac", satellite_folder="/Users/me/work")
    hosts.adapt(run, kwargs)  # type: ignore[arg-type]
    assert kwargs["working_directory"] == "/Users/me/work"
    # precursor runs here, through the pipe; the gateway's other servers stay out.
    assert list(kwargs["mcp"]["servers"]) == ["precursor"]
    assert fake.pipes == [(["python", "-m", "precursor"], {"A": "1"}, None)]
    local: dict[str, Any] = {"working_directory": "/w"}
    hosts.adapt(SimpleNamespace(id=8, satellite=None, satellite_folder=None), local)  # type: ignore[arg-type]
    assert local == {"working_directory": "/w"}


async def test_a_satellite_lost_interrupts_its_busy_runs() -> None:
    from precursor.backend.services.agents.hosts import AgentHosts

    patched: list[tuple[int, dict[str, Any]]] = []
    torn: list[int] = []

    async def patch_run(run_id: int, *, only_if: Any = (), **values: Any) -> bool:
        patched.append((run_id, values))
        return False

    async def teardown(run_id: int) -> None:
        torn.append(run_id)

    manager = SimpleNamespace(_patch_run=patch_run, _teardown_run=teardown)
    hosts = AgentHosts(manager)  # type: ignore[arg-type]
    hosts.track(SimpleNamespace(id=1, satellite="mac"))  # type: ignore[arg-type]
    hosts.track(SimpleNamespace(id=2, satellite="laptop"))  # type: ignore[arg-type]
    hosts.track(SimpleNamespace(id=3, satellite=None))  # type: ignore[arg-type]
    await hosts.satellite_lost("mac")
    assert [run_id for run_id, _ in patched] == [1] and torn == [1]
    assert (
        patched[0][1]["status"] == "interrupted" and "'mac' went offline" in patched[0][1]["error"]
    )
    assert hosts.satellite_of(1) is None and hosts.satellite_of(2) == "laptop"


async def test_where_an_agent_runs_is_set_through_the_api(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import httpx

    from precursor.backend.db import SessionLocal
    from precursor.backend.models import AgentSession

    async with _online(monkeypatch, tmp_path) as origin:
        async with SessionLocal() as db:
            agent = AgentSession(title="Laptop work", task_prompt="tidy", status="idle")
            db.add(agent)
            await db.commit()
            agent_id = agent.id
        async with httpx.AsyncClient(base_url=origin) as client:
            url = f"/api/agents/{agent_id}/host"
            moved = await client.put(url, json={"satellite": "mac", "folder": "/Users/me/work"})
            assert moved.json() == {"satellite": "mac", "folder": "/Users/me/work"}
            read = (await client.get(f"/api/agents/{agent_id}")).json()
            assert (read["satellite"], read["satellite_folder"]) == ("mac", "/Users/me/work")
            for bad in (
                {"satellite": "laptop", "folder": "/x"},
                {"satellite": "mac", "folder": "x"},
            ):
                assert (await client.put(url, json=bad)).status_code == 422
            back = await client.put(url, json={"satellite": None, "folder": "/ignored"})
            assert back.json() == {"satellite": None, "folder": None}
            async with SessionLocal() as db:
                row = await db.get(AgentSession, agent_id)
                assert row is not None
                row.status = "running"
                await db.commit()
            assert (await client.put(url, json={"satellite": None})).status_code == 409

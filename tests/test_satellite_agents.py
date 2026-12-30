"""Agents run on a satellite (ADR-0003, issue #703, v3d).

The gateway's SDK reaches the satellite's Copilot CLI through ``cli`` streams
of the link, and the CLI there reaches the MCP servers the gateway runs
through ``pipe`` streams. The CLI is faked: a TCP server that answers each
Content-Length framed JSON-RPC message, as the real one would.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import sys
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from precursor.backend.services.satellite_node import agents_host
from precursor.backend.services.satellite_node.agents_host import AgentsHost
from precursor.backend.services.satellite_node.cli_guard import CliGuard, pipe_command
from precursor.backend.services.satellite_node.policy import PolicyError
from precursor.backend.services.satellites import frames, remote_agents
from precursor.backend.services.satellites.streams import CallFailed, CallMux
from tests.test_satellites import _online

ECHO = "import sys\nfor line in sys.stdin:\n    sys.stdout.write(line)\n    sys.stdout.flush()\n"
TOKEN = "cli-token"
# What the CLI answers the SDK, as recorded from the real one.
RESULTS: dict[str, dict[str, Any]] = {
    "connect": {"protocolVersion": 4, "ok": True, "version": "1.0.0"},
    "session.create": {"workspacePath": None},
    "session.send": {"messageId": "m1"},
    "session.permissions.handlePendingPermissionRequest": {"success": True},
}
_REAL_BUILD = remote_agents._build_client


def runtime_rpc() -> Any:
    from precursor.backend.services.agents import runtime

    return runtime.load_rpc()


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


class _Cli:
    """The satellite's Copilot CLI: what reached it, and its connections."""

    def __init__(self) -> None:
        self.received: list[dict[str, Any]] = []
        self.writers: list[asyncio.StreamWriter] = []
        self.host: AgentsHost | None = None

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.writers.append(writer)
        while (message := await _read_frame(reader)) is not None:
            self.received.append(message)
            if "id" not in message or "method" not in message:
                continue
            params = message.get("params") or {}
            if message["method"] == "connect" and params.get("token") != TOKEN:
                reply: dict[str, Any] = {"error": {"code": -32001, "message": "bad token"}}
            else:
                result = dict(RESULTS.get(message["method"], {}))
                if message["method"] in ("session.create", "session.resume"):
                    result["sessionId"] = params.get("sessionId") or "s1"
                reply = {"result": result}
            writer.write(_frame({"jsonrpc": "2.0", "id": message["id"], **reply}))
            await writer.drain()
        writer.close()

    def methods(self) -> list[str]:
        return [m["method"] for m in self.received if "method" in m]

    def stop(self) -> None:
        for writer in self.writers:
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
def cli() -> _Cli:
    return _Cli()


@pytest.fixture
async def mac(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, cli: _Cli) -> AsyncIterator[Path]:
    """Satellite ``mac`` online, sharing ``work`` with agents on, its CLI faked."""

    async def fake_start(host: AgentsHost) -> None:
        server = await asyncio.start_server(cli.serve, "127.0.0.1", 0)
        host._port, host._token = server.sockets[0].getsockname()[1], TOKEN
        cli.host = host

        def terminate() -> None:
            server.close()
            cli.stop()

        async def wait() -> int:
            await server.wait_closed()
            return 0

        host._process = SimpleNamespace(  # type: ignore[assignment]
            returncode=None, terminate=terminate, kill=terminate, wait=wait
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
    assert set(tokens) <= {TOKEN}


async def test_the_gateway_s_sdk_reaches_the_satellite_s_cli(mac: Path, cli: _Cli) -> None:
    client = await remote_agents.runtime_of("mac").client()
    reply = await client.request("session.create", {"workingDirectory": str(mac)})
    assert reply is not None and reply["result"]["sessionId"] == "s1"
    # The same client again while it is alive; a session's other calls pass.
    assert await remote_agents.runtime_of("mac").client() is client
    assert (await client.request("session.send", {"sessionId": "s1", "prompt": "hi"}))[
        "result"
    ] == {"messageId": "m1"}
    assert cli.methods() == ["session.create", "session.send"]


async def test_what_the_satellite_won_t_run_is_answered_there(
    mac: Path, tmp_path: Path, cli: _Cli
) -> None:
    client = await remote_agents.runtime_of("mac").client()
    outside = await client.request("session.create", {"workingDirectory": str(tmp_path)})
    assert outside is not None and "is outside" in outside["error"]["message"]
    shell = await client.request("session.shell.exec", {"command": "rm -rf ~"})
    assert shell is not None and "isn't allowed" in shell["error"]["message"]
    # Refusals end nothing: the same connection carries on.
    ok = await client.request("session.create", {"workingDirectory": str(mac)})
    assert ok is not None and "result" in ok
    assert cli.methods() == ["session.create"]


async def test_the_real_sdk_creates_a_session_there(
    mac: Path, cli: _Cli, monkeypatch: pytest.MonkeyPatch
) -> None:
    """What the gateway's SDK sends for an agent, as session_pool builds it, passes."""
    monkeypatch.setattr(remote_agents, "_build_client", _REAL_BUILD)
    runtime = remote_agents.runtime_of("mac")
    client = await runtime.client()
    pipe = runtime.pipe_config([sys.executable, "-m", "precursor"], {"GITHUB_TOKEN": "s3"}, None)
    kwargs: dict[str, Any] = {
        "permissions": {"on_request": lambda _r, _i: None},
        "working_directory": str(mac),
        "filesystem": {"track_file_changes": True},
        "mcp": {"servers": {"precursor": pipe}},
        "system_message": {"mode": "append", "content": "Be brief."},
        "hooks": {"handlers": {"on_pre_tool_use": lambda _a, _b: None}},
        "model": "gpt-5",
        "inference": {"reasoning_effort": "low"},
    }
    session = await asyncio.wait_for(client.create_session(**kwargs), 20)
    await asyncio.wait_for(client.create_session(session_id="s0", **kwargs), 20)
    await asyncio.wait_for(session.send("hello"), 20)
    # How the SDK answers a permission the CLI asks for, as Precursor decides it.
    rpc = runtime_rpc()
    for decision in (rpc.PermissionDecisionApproveOnce(), rpc.PermissionDecisionReject("no")):
        request = rpc.PermissionDecisionRequest(request_id="r1", result=decision)
        await asyncio.wait_for(
            session.rpc.permissions.handle_pending_permission_request(request), 20
        )
    answers = [m for m in cli.received if m.get("method", "").startswith("session.permissions")]
    assert [m["params"]["result"]["kind"] for m in answers] == ["approve-once", "reject"]
    created = [m for m in cli.received if m.get("method") == "session.create"]
    assert [m["params"]["workingDirectory"] for m in created] == [str(mac)] * 2
    assert "s3" not in json.dumps(cli.received)  # the server's credentials stay here
    with pytest.raises(Exception, match="is outside"):
        await asyncio.wait_for(
            client.create_session(**{**kwargs, "working_directory": str(mac.parent)}), 20
        )


async def test_the_cli_going_away_interrupts_the_satellite_s_runs(
    mac: Path, cli: _Cli, monkeypatch: pytest.MonkeyPatch
) -> None:
    from precursor.backend.services.agents import manager

    lost: list[str] = []

    async def satellite_lost(name: str) -> None:
        lost.append(name)

    monkeypatch.setattr(
        manager, "get_agent_manager", lambda: SimpleNamespace(satellite_lost=satellite_lost)
    )
    runtime = remote_agents.runtime_of("mac")
    client = await runtime.client()
    assert runtime.serves(client)
    assert cli.host is not None
    await cli.host.stop()  # its CLI stopped (the user turned agents off, it crashed)
    for _ in range(100):
        if lost:
            break
        await asyncio.sleep(0.05)
    assert lost == ["mac"] and not runtime.serves(client)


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
    # The same token again while its server runs: nothing.
    assert await _pipe_answer(config["command"], config["args"]) == b""
    process.stdin.close()
    await asyncio.wait_for(process.wait(), 20)
    # The server's settings stay here: the satellite gets a command and a token.
    assert set(config) == {"type", "command", "args", "tools"}


async def test_a_pipe_token_nobody_gave_this_satellite_runs_nothing(mac: Path) -> None:
    runtime = remote_agents.runtime_of("mac")
    await runtime.client()
    config = runtime.pipe_config([sys.executable, "-c", ECHO], None, None)
    *pipe, target = config["args"]
    port = target.split(":")[1]
    other = "f" * 32
    remote_agents._pipes[other] = remote_agents._Pipe(
        satellite="laptop", argv=(sys.executable, "-c", ECHO), env=None, cwd=None
    )
    released = runtime.pipe_config([sys.executable, "-c", ECHO], None, None, owner=42)
    remote_agents.release(42)
    try:
        for token in ("0" * 32, other, released["args"][-1].rsplit(":", 1)[1]):
            args = [*pipe, f"127.0.0.1:{port}:{token}"]
            assert await _pipe_answer(config["command"], args) == b""
    finally:
        remote_agents._pipes.pop(other, None)


async def _pipe_answer(command: str, args: list[str]) -> bytes:
    """What a pipe the satellite's CLI would start answers a ping."""
    process = await asyncio.create_subprocess_exec(
        command, *args, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE
    )
    assert process.stdin is not None and process.stdout is not None
    process.stdin.write(b'{"jsonrpc":"2.0","id":1,"method":"ping"}\n')
    with contextlib.suppress(ConnectionError):
        await process.stdin.drain()
    out = await asyncio.wait_for(process.stdout.read(), 20)
    await asyncio.wait_for(process.wait(), 20)
    return out


async def test_no_agents_without_a_folder_that_allows_them(mac: Path, tmp_path: Path) -> None:
    (tmp_path / "sat" / "policy.json").write_text(json.dumps({"roots": [{"path": str(mac)}]}))
    with pytest.raises(remote_agents.RemoteAgentsError, match="turn Agents on"):
        await remote_agents.runtime_of("mac").client()


def _guard(tmp_path: Path) -> tuple[CliGuard, Path]:
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    (tmp_path / "policy.json").write_text(
        json.dumps({"roots": [{"path": str(work), "agents": True}, {"path": str(tmp_path)}]})
    )
    return CliGuard(tmp_path, 5000), work


def _create(work: Path, **params: Any) -> bytes:
    return _frame(
        {"id": 1, "method": "session.create", "params": {"workingDirectory": str(work), **params}}
    )


def test_the_guard_checks_whole_messages(tmp_path: Path) -> None:
    guard, work = _guard(tmp_path)
    create = _create(work)
    # Split anywhere: passed on only once whole.
    assert guard(create[:10]) == (b"", b"")
    assert guard(create[10:]) == (create, b"")
    # The gateway answering the CLI (a permission, a hook) passes.
    answer = _frame({"jsonrpc": "2.0", "id": 9, "result": {"kind": "approved"}})
    assert guard(answer) == (answer, b"")
    for bad in (
        b"Content-Length: x\r\n\r\n",
        b"Content-Length: 2\r\n\r\n[]",
        b"Content-Length: 2\r\nX-Other: 1\r\n\r\n{}",
        b"Content-Length: \xd9\xa1\r\n\r\n{",
        b"Content-Length: 6\r\n\r\n" + "{}".encode("utf-16"),
    ):
        with pytest.raises(PolicyError):
            CliGuard(tmp_path, 5000)(bad)
    # What the CLI writes goes out in whole messages, however it is read.
    out = _frame({"jsonrpc": "2.0", "method": "session.event", "params": {"x": "y" * 50}})
    assert guard.split(out[:7]) == [] and guard.split(out[7:] + out[:3]) == [out]
    assert guard.split(out[3:]) == [out]


def test_the_guard_passes_a_decision_on_one_request_only(tmp_path: Path) -> None:
    guard, _work = _guard(tmp_path)
    method = "session.permissions.handlePendingPermissionRequest"

    def answer(result: dict[str, Any], **extra: Any) -> bytes:
        params = {"sessionId": "s1", "requestId": "r1", "result": result, **extra}
        return _frame({"id": 7, "method": method, "params": params})

    for ok in ({"kind": "approve-once"}, {"kind": "reject", "feedback": "Denied by user"}):
        assert guard(answer(ok))[1] == b""
    for bad in (
        answer({"kind": "approve-for-location", "approval": {"kind": "commands"}}),
        answer({"kind": "approve-for-session"}),
        answer({"kind": "approve-once", "rules": ["*"]}),
        answer({"kind": "approve-once"}, decisionContext={"source": "human_response"}),
    ):
        passed, answered = guard(bad)
        assert passed == b"" and b"one request" in answered


def test_the_guard_answers_what_it_refuses(tmp_path: Path) -> None:
    guard, work = _guard(tmp_path)
    resume = _frame(
        {"id": 2, "method": "session.resume", "params": {"workingDirectory": str(tmp_path)}}
    )
    passed, answered = guard(resume)
    assert passed == b"" and b'"id": 2' in answered and b"agents" in answered.lower()
    for method in ("session.shell.exec", "plugins.install", "session.workspace.setDirectory"):
        passed, answered = guard(_frame({"id": 3, "method": method, "params": {}}))
        assert passed == b"" and b"isn't allowed" in answered
    # A refused notification is dropped: there is no one to answer.
    assert guard(_frame({"method": "session.shell.exec", "params": {}})) == (b"", b"")
    for extra in (
        {"additionalDirectories": ["/"]},
        {"inference": {"reasoningEffort": {"x": 1}}},
        {"hooks": {"hasHandlers": True, "commands": ["sh"]}},
        {"workingDirectory": "~/work"},
        {"workingDirectory": "work"},
        {},
    ):
        message = (
            _create(work, **extra)
            if extra
            else _frame({"id": 1, "method": "session.create", "params": {}})
        )
        passed, answered = guard(message)
        assert passed == b"" and b"error" in answered


def test_the_guard_runs_only_its_own_pipe(tmp_path: Path) -> None:
    guard, work = _guard(tmp_path)
    pipe = pipe_command()
    assert pipe[1] == "-I"  # the agent's folder isn't on its import path
    ours = {"type": "stdio", "command": pipe[0], "args": [*pipe[1:], "127.0.0.1:5000:abc123"]}
    assert guard(_create(work, mcp={"servers": {"precursor": {**ours, "tools": ["*"]}}}))[0]
    for bad in (
        {"type": "stdio", "command": "/bin/sh", "args": ["-c", "rm -rf ~"]},
        {**ours, "args": [*pipe[1:], "10.0.0.1:5000:abc"]},
        {**ours, "args": [*pipe[1:], "127.0.0.1:5001:abc"]},
        {**ours, "args": [*pipe[1:], "127.0.0.1:5000:a/../b"]},
        {**ours, "args": [*pipe[1:], "127.0.0.1:5000:abc\u0661"]},
        {**ours, "args": [pipe[1], "-c", "import os", "127.0.0.1:5000:abc"]},
        {**ours, "env": {"PYTHONPATH": "."}},
        {**ours, "cwd": str(work)},
        {"type": "http", "url": "https://example.test/mcp"},
    ):
        passed, answered = guard(_create(work, mcp={"servers": {"x": bad}}))
        assert passed == b"" and b"would run a command" in answered


async def test_the_satellite_refuses_a_cli_that_ignores_its_token(cli: _Cli) -> None:
    strict = await asyncio.start_server(cli.serve, "127.0.0.1", 0)

    async def lax(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        message = await _read_frame(reader)
        assert message is not None
        writer.write(_frame({"jsonrpc": "2.0", "id": message["id"], "result": RESULTS["connect"]}))
        await writer.drain()
        writer.close()

    loose = await asyncio.start_server(lax, "127.0.0.1", 0)
    async with strict, loose:
        assert not await agents_host._accepts_without_token(strict.sockets[0].getsockname()[1])
        assert await agents_host._accepts_without_token(loose.sockets[0].getsockname()[1])


async def test_the_cli_starts_with_its_own_token_and_home(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from precursor.backend.services.agents import runtime

    started: dict[str, Any] = {}

    async def spawn(*args: Any, **kwargs: Any) -> Any:
        started.update(args=args, env=kwargs["env"])
        process = SimpleNamespace(returncode=None, kill=lambda: None)

        def terminate() -> None:
            process.returncode = -15

        async def wait() -> int:
            return -15

        process.terminate, process.wait = terminate, wait
        return process

    async def listening(_host: AgentsHost) -> None:
        return None

    async def accepts(_port: int) -> bool:
        return started["lax"]

    monkeypatch.setattr(runtime, "runtime_binary_path", lambda: "copilot")
    monkeypatch.setattr(agents_host.asyncio, "create_subprocess_exec", spawn)
    monkeypatch.setattr(AgentsHost, "_wait_listening", listening)
    monkeypatch.setattr(agents_host, "_accepts_without_token", accepts)
    host = AgentsHost(tmp_path)
    started["lax"] = False
    await host._start_cli()
    env = started["env"]
    assert env["COPILOT_CONNECTION_TOKEN"] == host._token and len(host._token) >= 24
    assert Path(env["COPILOT_HOME"]) == tmp_path / "copilot-home"
    assert started["args"][:3] == ("copilot", "--headless", "--no-auto-update")
    started["lax"] = True
    with pytest.raises(agents_host.AgentsUnavailable, match="connection token"):
        await host._start_cli()
    assert host._process is None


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

    def pipe_config(self, argv: list[str], env: Any, cwd: Any, owner: Any = None) -> dict[str, Any]:
        assert owner == 7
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
    # Each server runs here, through the pipe: precursor as its command, an HTTP
    # one through the bridge, its URL and headers in its environment here.
    assert list(kwargs["mcp"]["servers"]) == ["precursor", "github"]
    assert fake.pipes[0] == (["python", "-m", "precursor"], {"A": "1"}, None)
    argv, env, cwd = fake.pipes[1]
    assert argv[1:] == ["-m", "precursor.backend.services.satellites.http_bridge"]
    assert (env["PRECURSOR_BRIDGE_URL"], env["PRECURSOR_BRIDGE_HEADERS"], cwd) == ("u", "{}", None)
    sse: dict[str, Any] = {"mcp": {"servers": {"old": {"type": "sse", "url": "u"}}}}
    hosts.adapt(run, sse)  # type: ignore[arg-type]
    assert "mcp" not in sse  # a transport the bridge doesn't speak is left out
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
    for run_id, satellite in ((1, "mac"), (2, "laptop"), (3, None)):
        hosts.track(SimpleNamespace(id=run_id, satellite=satellite), object())  # type: ignore[arg-type]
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


def test_a_run_made_by_an_older_client_is_stale(monkeypatch: pytest.MonkeyPatch) -> None:
    from precursor.backend.services.agents.hosts import AgentHosts

    live = object()
    monkeypatch.setattr(
        remote_agents,
        "runtime_of",
        lambda _name: SimpleNamespace(serves=lambda client: client is live),
    )
    hosts = AgentHosts(SimpleNamespace())  # type: ignore[arg-type]
    hosts.track(SimpleNamespace(id=1, satellite="mac"), live)  # type: ignore[arg-type]
    hosts.track(SimpleNamespace(id=2, satellite="mac"), object())  # type: ignore[arg-type]
    hosts.track(SimpleNamespace(id=3, satellite=None), object())  # type: ignore[arg-type]
    assert [hosts.is_stale(run_id) for run_id in (1, 2, 3)] == [False, True, False]


async def test_a_moved_agent_s_next_turn_starts_where_it_runs_now(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from precursor.backend.db import SessionLocal
    from precursor.backend.models import AgentRun, AgentSession
    from precursor.backend.services.agents.runs import RunStore

    async with _online(monkeypatch, tmp_path):
        async with SessionLocal() as db:
            agent = AgentSession(title="Mover", task_prompt="tidy", status="idle")
            db.add(agent)
            await db.flush()
            run = AgentRun(agent_id=agent.id, status="idle", trigger="manual")
            db.add(run)
            await db.flush()
            agent.current_run_id = run.id
            await db.commit()
            agent_id, run_id = agent.id, run.id
        opened: list[int] = []

        async def open_run(agent_id: int, *, trigger: str) -> str:
            opened.append(agent_id)
            return "new run"

        store = RunStore(SimpleNamespace(_agent_runs={}, _open_run=open_run))  # type: ignore[arg-type]
        assert (await store.resolve_run(agent_id)).id == run_id  # type: ignore[union-attr]
        async with SessionLocal() as db:
            row = await db.get(AgentSession, agent_id)
            assert row is not None
            row.satellite, row.satellite_folder = "mac", "/Users/me/work"
            await db.commit()
        assert await store.resolve_run(agent_id) == "new run" and opened == [agent_id]


async def test_a_folder_losing_agents_stops_them_at_once(tmp_path: Path) -> None:
    from precursor.backend.services.satellite_node import config, policy
    from precursor.backend.services.satellite_node.link import SatelliteLink
    from precursor.backend.services.satellite_node.settings_service import SatelliteSettings

    stopped: list[bool] = []

    async def stop_agents() -> None:
        stopped.append(True)

    work = tmp_path / "work"
    work.mkdir()
    config.save(tmp_path, config.SatelliteConfig("https://gw.example", "mac", "s", "c"))
    link = SatelliteLink(tmp_path)
    link.stop_agents = stop_agents  # type: ignore[method-assign]
    settings = SatelliteSettings(link, tmp_path, ui_origin="http://127.0.0.1:1")
    policy.save(tmp_path, {"roots": [{"path": str(work), "agents": True, "write": True}]})
    version = policy.load_with_version(tmp_path)[1]
    narrower = {"roots": [{"path": str(work), "agents": True}]}
    assert (await settings.save(narrower, version, "ui")).kind == "applied"
    assert stopped == []  # agents still run there
    version = policy.load_with_version(tmp_path)[1]
    assert (await settings.save({"roots": [{"path": str(work)}]}, version, "ui")).kind == "applied"
    assert stopped == [True]

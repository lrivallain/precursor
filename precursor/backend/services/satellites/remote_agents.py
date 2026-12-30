"""Agents run on a satellite: the gateway's side (ADR-0003, issue #703, v3d).

The gateway's Copilot SDK drives an agent the same way wherever it runs. For
one on a satellite, it connects over TCP (``RuntimeConnection.for_tcp``) to a
loopback port of this process; each connection there becomes a ``cli`` stream
of the satellite's link, to the Copilot CLI the satellite started for its
agents. Events, approvals, hooks and resumes go over that stream unchanged:
the CLI runs on the laptop, everything else stays here.

The MCP servers such an agent gets run here, not on the laptop: the CLI there
starts the satellite's ``pipe`` command for each one, which comes back as a
``pipe`` stream naming a token this module issued, and this process runs the
server it stands for (with its credentials, its database) and bridges it.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
from dataclasses import dataclass
from typing import Any

from precursor.backend.services.satellites.hub import SatelliteLink, SatelliteOffline, get_hub
from precursor.backend.services.satellites.streams import CallFailed, new_id

logger = logging.getLogger(__name__)

START_TIMEOUT_SECONDS = 60.0
_DEAD_STATES = frozenset({"disconnected", "error"})


class RemoteAgentsError(RuntimeError):
    """The satellite can't run agents now; its words."""


@dataclass(frozen=True)
class _Pipe:
    """An MCP server this gateway runs for an agent on ``satellite``."""

    satellite: str
    argv: tuple[str, ...]
    env: dict[str, str] | None
    cwd: str | None


_pipes: dict[str, _Pipe] = {}


class RemoteRuntime:
    """One satellite's Copilot CLI, as this gateway's SDK reaches it."""

    def __init__(self, name: str) -> None:
        self.name = name
        self._link: SatelliteLink | None = None
        self._server: asyncio.Server | None = None
        self._client: Any | None = None
        self._pipe: tuple[list[str], int] | None = None
        self._lock = asyncio.Lock()

    async def client(self) -> Any:
        """A started SDK client of the satellite's CLI (started there if needed)."""
        link = get_hub().link(self.name)
        if link is None:
            raise SatelliteOffline(self.name)
        async with self._lock:
            if self._client is not None and self._link is link and _alive(self._client):
                return self._client
            await self._reset()
            try:
                info = await link.calls.call("agents.start", {}, timeout=START_TIMEOUT_SECONDS)
            except CallFailed as exc:
                raise RemoteAgentsError(f"Satellite '{self.name}' can't run agents: {exc}") from exc
            self._pipe = (list(info["pipe"]), int(info["pipe_port"]))
            self._link = link
            self._server = await asyncio.start_server(self._on_local, "127.0.0.1", 0)
            port = self._server.sockets[0].getsockname()[1]
            self._client = _build_client(port, str(info["token"]))
            await asyncio.wait_for(self._client.start(), START_TIMEOUT_SECONDS)
            logger.info("Connected to satellite %s's Copilot CLI.", self.name)
            return self._client

    async def _on_local(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """The SDK connected: carry the connection to the satellite's CLI."""
        link = self._link
        if link is None or get_hub().link(self.name) is not link:
            writer.close()
            return
        stream_id = new_id()
        try:
            await link.streams.open(stream_id, "cli")
        except (ConnectionError, ValueError):
            writer.close()
            return
        link.streams.bridge(stream_id, reader, writer)

    def pipe_config(
        self, argv: list[str], env: dict[str, str] | None, cwd: str | None
    ) -> dict[str, Any]:
        """The stdio MCP config that runs ``argv`` here for an agent on the satellite."""
        if self._pipe is None:
            raise RemoteAgentsError(f"Satellite '{self.name}' isn't ready for agents.")
        command, port = self._pipe
        token = secrets.token_hex(16)
        _pipes[token] = _Pipe(satellite=self.name, argv=tuple(argv), env=env, cwd=cwd)
        return {
            "type": "stdio",
            "command": command[0],
            "args": [*command[1:], f"127.0.0.1:{port}:{token}"],
            "tools": ["*"],
        }

    async def _reset(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            with contextlib.suppress(Exception):
                await client.force_stop()
        if self._server is not None:
            self._server.close()
            self._server = None
        self._link = None
        for token in [t for t, p in _pipes.items() if p.satellite == self.name]:
            _pipes.pop(token, None)

    async def close(self) -> None:
        async with self._lock:
            await self._reset()


def _alive(client: Any) -> bool:
    return getattr(client, "_state", None) not in _DEAD_STATES


def _build_client(port: int, token: str) -> Any:
    from precursor.backend.services.agents import runtime

    sdk = runtime.load_sdk()
    connection = sdk.RuntimeConnection.for_tcp("127.0.0.1", port, connection_token=token)
    return sdk.CopilotClient(mode="coding-agent", runtime=connection)


_runtimes: dict[str, RemoteRuntime] = {}


def runtime_of(name: str) -> RemoteRuntime:
    if name not in _runtimes:
        _runtimes[name] = RemoteRuntime(name)
    return _runtimes[name]


async def open_pipe(link: SatelliteLink, frame: dict[str, Any]) -> None:
    """Run the MCP server a ``pipe`` stream names, and bridge it (the stream is taken)."""
    stream_id = str(frame["stream"])
    pipe = _pipes.get(str(frame.get("token") or ""))
    if pipe is None or pipe.satellite != link.name:
        link.streams.drop(stream_id)
        await link.streams.refuse(stream_id, "Unknown MCP server.")
        return
    try:
        process = await asyncio.create_subprocess_exec(
            *pipe.argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            env=pipe.env,
            cwd=pipe.cwd,
        )
    except OSError as exc:
        link.streams.drop(stream_id)
        await link.streams.refuse(stream_id, f"Couldn't start the MCP server: {exc}")
        return
    assert process.stdout is not None and process.stdin is not None
    link.streams.bridge(stream_id, process.stdout, process.stdin)
    link.spawn(_reap(process))


async def _reap(process: asyncio.subprocess.Process) -> None:
    """The server ends when its stdin closes; one that lingers is stopped."""
    with contextlib.suppress(Exception):
        await process.wait()


async def link_closed(name: str) -> None:
    """Satellite ``name`` went away: its CLI connection is gone, and its runs with it."""
    runtime = _runtimes.get(name)
    if runtime is not None:
        await runtime.close()
    from precursor.backend.services.agents.manager import get_agent_manager

    await get_agent_manager().satellite_lost(name)


async def handle_frame(link: SatelliteLink, frame: dict[str, Any]) -> None:
    """The call and stream frames of a satellite's link, on the gateway."""
    kind = frame["type"]
    if kind == "reply":
        link.calls.answer(frame)
    elif kind == "stream_data":
        await link.streams.feed(frame)
    elif kind == "stream_close":
        link.streams.ended(frame)
    elif kind == "stream_open":
        stream_id = str(frame["stream"])
        if frame["kind"] != "pipe":
            await link.streams.refuse(stream_id, "Only the gateway opens CLI streams.")
            return
        # Taken at once: the data that follows waits in it while the server starts.
        link.streams.accept(stream_id)
        link.spawn(open_pipe(link, frame))
    elif kind == "call":
        await link.calls.serve(frame, _no_calls)


async def _no_calls(method: str, _params: dict[str, Any]) -> Any:
    raise ValueError(f"The gateway answers no call {method!r}.")

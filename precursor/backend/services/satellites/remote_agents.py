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
    owner: int | None = None  # the agent run it was issued for


_pipes: dict[str, _Pipe] = {}
# Tokens whose server is running: one at a time each, so a token seen on the
# laptop (it is in the pipe's command line) can't open a second one beside it.
_live: set[str] = set()
# The MCP servers running for each satellite's agents, stopped with its runtime.
_servers: dict[str, set[asyncio.subprocess.Process]] = {}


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
            client = self._client = _build_client(port, str(info["token"]))
            try:
                await asyncio.wait_for(client.start(), START_TIMEOUT_SECONDS)
            except Exception as exc:
                await self._reset()  # never cache a client that didn't start
                raise RemoteAgentsError(
                    f"Couldn't reach satellite '{self.name}''s Copilot CLI: {exc}"
                ) from exc
            logger.info("Connected to satellite %s's Copilot CLI.", self.name)
            return client

    def serves(self, client: Any) -> bool:
        """Whether ``client`` is this runtime's current, live client."""
        return client is self._client and _alive(client)

    async def _on_local(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """The SDK connected: carry the connection to the satellite's CLI."""
        link, client, server = self._link, self._client, self._server
        if server is not None:
            # The SDK's one connection: nothing else on this machine connects after it.
            server.close()
        if link is None or get_hub().link(self.name) is not link:
            writer.close()
            return
        stream_id = new_id()
        try:
            await link.streams.open(stream_id, "cli")
        except Exception:
            writer.close()
            return
        link.streams.bridge(
            stream_id, reader, writer, on_end=lambda: link.spawn(self._connection_lost(client))
        )

    async def _connection_lost(self, client: Any) -> None:
        """The CLI connection of ``client`` ended (the CLI stopped, a refusal ended it):
        its sessions are gone, and its busy runs are interrupted."""
        async with self._lock:
            if client is None or client is not self._client:
                return  # an older client, already replaced
            await self._reset()
        from precursor.backend.services.agents.manager import get_agent_manager

        await get_agent_manager().satellite_lost(self.name)

    def pipe_config(
        self,
        argv: list[str],
        env: dict[str, str] | None,
        cwd: str | None,
        owner: int | None = None,
    ) -> dict[str, Any]:
        """The stdio MCP config that runs ``argv`` here for an agent on the satellite.

        Its token lasts until ``release(owner)`` (the run's session ended) or
        the runtime resets."""
        if self._pipe is None:
            raise RemoteAgentsError(f"Satellite '{self.name}' isn't ready for agents.")
        command, port = self._pipe
        token = secrets.token_hex(16)
        _pipes[token] = _Pipe(satellite=self.name, argv=tuple(argv), env=env, cwd=cwd, owner=owner)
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
        for process in _servers.pop(self.name, set()):
            with contextlib.suppress(ProcessLookupError):
                process.kill()

    def runs_on(self, link: SatelliteLink) -> bool:
        return self._link is link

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


def release(owner: int) -> None:
    """The tokens issued for an agent run whose session ended stop working."""
    for token in [t for t, p in _pipes.items() if p.owner == owner]:
        _pipes.pop(token, None)


async def open_pipe(link: SatelliteLink, frame: dict[str, Any]) -> None:
    """Run the MCP server a ``pipe`` stream names, and bridge it (the stream is taken)."""
    stream_id = str(frame["stream"])
    token = str(frame.get("token") or "")
    pipe = _pipes.get(token)
    if pipe is None or pipe.satellite != link.name or token in _live:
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
    _servers.setdefault(link.name, set()).add(process)
    _live.add(token)
    link.streams.bridge(stream_id, process.stdout, process.stdin)
    link.spawn(_reap(link.name, process, token))


async def _reap(name: str, process: asyncio.subprocess.Process, token: str) -> None:
    """The server ends when its stdin closes (or its runtime stops it)."""
    with contextlib.suppress(Exception):
        await process.wait()
    _servers.get(name, set()).discard(process)
    _live.discard(token)


async def link_closed(link: SatelliteLink) -> None:
    """A satellite's link closed: if its agents' CLI connection ran on it, that
    is gone, and their busy runs are interrupted. Whether or not a newer link
    already replaced it: a replaced link's streams end too."""
    runtime = _runtimes.get(link.name)
    if runtime is None or not runtime.runs_on(link):
        return
    await runtime.close()
    from precursor.backend.services.agents.manager import get_agent_manager

    await get_agent_manager().satellite_lost(link.name)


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

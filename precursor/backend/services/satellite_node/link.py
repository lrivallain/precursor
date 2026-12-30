"""The satellite's outbound connection to its gateway.

It passes the tunnel's relay with a connect token (from the pairing link, then
from the gateway's ``token`` frames), and the gateway's gate with its session
cookie. It says ``hello``, then serves an MCP session for each ``open`` frame.
After a drop it reconnects with a growing delay; a 4401 close (signed out on
the gateway) stops it for good.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
from collections.abc import Awaitable, Callable, Coroutine
from pathlib import Path
from typing import Any

import httpx
from mcp.server.mcpserver import MCPServer
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidHandshake, InvalidStatus

from precursor import __version__
from precursor.backend.services.remote_access.gate import COOKIE_NAME
from precursor.backend.services.satellite_node import config, journal, policy
from precursor.backend.services.satellite_node.agents_host import AgentsHost, AgentsUnavailable
from precursor.backend.services.satellite_node.tools import build_server
from precursor.backend.services.satellites import frames
from precursor.backend.services.satellites.frames import REVOKED_CLOSE_CODE
from precursor.backend.services.satellites.mux import McpMux
from precursor.backend.services.satellites.pairing_link import PairingLink
from precursor.backend.services.satellites.streams import CallMux, StreamMux, new_id

logger = logging.getLogger(__name__)

CONNECT_PATH = "/api/remote/satellites/connect"
PAIR_PATH = "/api/remote/satellites/pair"
_CLIENT_ID = "precursor-satellite"
BACKOFF_SECONDS = (1, 2, 5, 10, 30, 60)
_AGENT_FRAMES = frozenset({"call", "reply", "stream_open", "stream_data", "stream_close"})


async def _open_pipe(
    streams: StreamMux, token: str, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> None:
    """A pipe from the CLI to an MCP server the gateway runs (``pipe.py``)."""
    stream_id = new_id()
    try:
        await streams.open(stream_id, "pipe", token=token)
    except (ConnectionError, frames.FrameError):
        writer.close()
        return
    streams.bridge(stream_id, reader, writer)


class SignedOut(RuntimeError):
    """The gateway no longer knows this satellite: pair it again."""


class PairingFailed(RuntimeError):
    pass


def _relay_headers(connect_token: str) -> dict[str, str]:
    return {
        "X-Tunnel-Authorization": f"tunnel {connect_token}",
        "X-Client-Id": _CLIENT_ID,
        "User-Agent": f"precursor-satellite/{__version__}",
    }


def ws_url(url: str) -> str:
    scheme, rest = url.split("://", 1)
    return f"{'wss' if scheme == 'https' else 'ws'}://{rest}{CONNECT_PATH}"


async def pair(link: PairingLink) -> str:
    """Exchange the link's one-time code for this satellite's session token."""
    try:
        async with httpx.AsyncClient(timeout=30, follow_redirects=False) as client:
            response = await client.post(
                f"{link.url}{PAIR_PATH}",
                json={"code": link.code, "name": link.name},
                headers=_relay_headers(link.token),
            )
    except httpx.HTTPError as exc:
        raise PairingFailed(f"Could not reach the gateway at {link.url}: {exc}") from exc
    if response.status_code in (301, 302, 303, 307, 308, 403):
        raise PairingFailed("The tunnel refused the link's access token; make a new link.")
    if response.status_code != 200:
        detail = response.json().get("detail") if response.content else None
        raise PairingFailed(str(detail or f"The gateway answered HTTP {response.status_code}."))
    token = response.json().get("token")
    if not isinstance(token, str) or not token:
        raise PairingFailed("The gateway sent no session token.")
    return token


ServerFactory = Callable[[str | Path], MCPServer]
Connector = Callable[..., Any]


def _has_cli() -> bool:
    """Whether a Copilot CLI is here for the gateway's agents (told in ``hello``)."""
    from precursor.backend.services.agents.runtime import runtime_binary_path

    try:
        return runtime_binary_path() is not None
    except Exception:  # a probe: never what stops the link
        return False


class SatelliteLink:
    def __init__(
        self,
        data_dir: str | Path,
        *,
        server_factory: ServerFactory = build_server,
        connector: Connector = connect,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        on_connected: Callable[[bool], None] = lambda _connected: None,
    ) -> None:
        self._data_dir = data_dir
        self._server = server_factory(data_dir)
        # Calls the gateway sends again after a drop are answered, never run twice (v3e).
        self.journal = journal.Journal()
        journal.install(self._server, self.journal)
        self._connect = connector
        self._sleep = sleep
        # Told when the link comes up and goes down (the runtime publishes it).
        self._on_connected = on_connected
        loaded = config.load(data_dir)
        if loaded is None:
            raise SignedOut("This satellite is not paired yet: run `precursor satellite pair`.")
        self.config = loaded
        # Set while sharing runs; cleared by a pause from the satellite's area.
        self._sharing = asyncio.Event()
        if not loaded.paused:
            self._sharing.set()
        else:
            self.journal.close()
        self._ws: ClientConnection | None = None
        # The Copilot CLI of the gateway's agents that run here (#703, v3d).
        self.agents = AgentsHost(data_dir)
        self._tasks: set[asyncio.Task[None]] = set()

    @property
    def paused(self) -> bool:
        return self.config.paused

    async def pause(self) -> None:
        """Stop sharing: close the link and keep it down, across restarts, until resumed.

        Sharing stops first, whatever happens to the file: a pause that can't
        be saved still holds until the process ends (``OSError`` says so).
        """
        self._sharing.clear()
        self.journal.close()  # nothing starts now, and what runs stops
        self.config = self.config.with_paused(True)
        ws = self._ws
        if ws is not None:
            await ws.close(code=1000, reason="paused by the satellite")
        config.save(self._data_dir, self.config)

    def resume(self) -> None:
        """Share again; saved first, so a failed save leaves it paused."""
        resumed = self.config.with_paused(False)
        config.save(self._data_dir, resumed)
        self.config = resumed
        self.journal.reopen()
        self._sharing.set()

    async def run_forever(self) -> None:
        """Stay connected; returns only by raising :class:`SignedOut`."""
        attempt = 0
        while True:
            if not self._sharing.is_set():
                logger.info("Sharing is paused; the link stays down until resumed.")
                await self._sharing.wait()
                attempt = 0
            connected = await self.run_once()
            attempt = 0 if connected else attempt + 1
            if self._sharing.is_set():
                await self._sleep(BACKOFF_SECONDS[min(attempt, len(BACKOFF_SECONDS) - 1)])

    async def run_once(self) -> bool:
        """One connection, until it drops; whether it got as far as connecting."""
        headers = {
            **_relay_headers(self.config.connect_token),
            "Cookie": f"{COOKIE_NAME}={self.config.session_token}",
        }
        try:
            async with self._connect(
                ws_url(self.config.url),
                additional_headers=headers,
                max_size=frames.MAX_FRAME_BYTES,
                ping_interval=20,
                ping_timeout=20,
                open_timeout=30,
            ) as ws:
                if not self._sharing.is_set():
                    return True  # paused while connecting
                logger.info("Connected to the gateway %s as %s.", self.config.url, self.config.name)
                self._ws = ws
                self._on_connected(True)
                try:
                    await self._serve(ws)
                finally:
                    self._ws = None
                    self._on_connected(False)
        except ConnectionClosed as exc:
            if exc.rcvd is not None and exc.rcvd.code == REVOKED_CLOSE_CODE:
                self.journal.close()
                raise SignedOut("The gateway signed this satellite out: pair it again.") from exc
            logger.info("The gateway connection closed (%s); reconnecting.", exc)
            return True
        except InvalidStatus as exc:
            await self._relay_refused(exc.response.status_code)
            return False
        except (OSError, InvalidHandshake, TimeoutError) as exc:
            logger.info("The gateway can't be reached (%s); retrying.", exc)
            return False
        except frames.FrameError as exc:
            logger.warning("The gateway sent a bad frame (%s); reconnecting.", exc)
        return True

    async def _relay_refused(self, status: int) -> None:
        """The relay or the gateway refused the handshake: maybe the connect token aged out."""
        logger.warning("The gateway refused the connection (HTTP %s).", status)
        if status not in (302, 401, 403) or not self.config.tunnel_id:
            return
        from precursor.backend.services.remote_access import devtunnel_cli

        with contextlib.suppress(devtunnel_cli.DevTunnelError):
            token = await devtunnel_cli.connect_token(self.config.tunnel_id)
            self._store_token(token, "")
            logger.info("Got a fresh connect token from the dev tunnels CLI.")

    def _store_token(self, token: str, valid_until: str) -> None:
        self.config = self.config.with_connect_token(token, valid_until)
        config.save(self._data_dir, self.config)

    async def _serve(self, ws: ClientConnection) -> None:
        lock = asyncio.Lock()

        async def send(text: str) -> None:
            async with lock:
                await ws.send(text)

        mux = McpMux(send)
        sessions: dict[str, asyncio.Task[None]] = {}
        streams, calls = StreamMux(send), CallMux(send)
        self.agents.open_pipe = functools.partial(_open_pipe, streams)
        await send(self._hello())
        try:
            async for raw in ws:
                frame = frames.decode(raw)
                if frame["type"] in _AGENT_FRAMES:
                    await self._handle_agents(frame, streams, calls)
                else:
                    await self._handle(frame, mux, sessions)
        finally:
            self.agents.open_pipe = None
            mux.close_all()
            streams.close_all()
            calls.close_all()
            # The gateway is gone (or sharing paused): its agents stop here too,
            # a running command with them. Their sessions stay on disk to resume.
            await self.agents.stop()
            for task in sessions.values():
                task.cancel()

    def _hello(self) -> str:
        try:
            shared = policy.load(self._data_dir).summary()
        except policy.PolicyError as exc:
            logger.warning("%s", exc)
            shared = {"roots": [], "error": str(exc)}
        return frames.encode(
            "hello",
            name=self.config.name,
            version=__version__,
            policy=shared,
            agents={"cli": _has_cli()},
            # A call sent again with its id is answered from the journal, while
            # this process (boot_id) runs.
            replay=True,
            boot_id=self.journal.boot_id,
        )

    async def _handle(
        self, frame: dict[str, Any], mux: McpMux, sessions: dict[str, asyncio.Task[None]]
    ) -> None:
        kind, session = frame["type"], str(frame.get("session") or "")
        if kind == "open":
            if mux.has(session):
                raise frames.FrameError(f"MCP session {session!r} is already open")
            read, write = mux.open(session)
            sessions[session] = asyncio.create_task(self._run_session(read, write))
        elif kind == "close":
            mux.close(session)
            task = sessions.pop(session, None)
            if task is not None:
                task.cancel()
        elif kind == "mcp":
            await mux.feed(session, frame["message"])
        elif kind == "token":
            self._store_token(frame["token"], str(frame.get("expires_at") or ""))

    async def _handle_agents(
        self, frame: dict[str, Any], streams: StreamMux, calls: CallMux
    ) -> None:
        """The gateway's agents that run here: its calls, and its streams to the CLI."""
        kind = frame["type"]
        if kind == "call":
            self._spawn(calls.serve(frame, self._call))
        elif kind == "reply":
            calls.answer(frame)
        elif kind == "stream_open":
            await self._open_cli(frame, streams)
        elif kind == "stream_data":
            await streams.feed(frame)
        elif kind == "stream_close":
            streams.ended(frame)

    async def _call(self, method: str, _params: dict[str, Any]) -> Any:
        if method == "agents.start":
            return await self.agents.start()
        raise ValueError(f"Unknown call {method!r}.")

    async def _open_cli(self, frame: dict[str, Any], streams: StreamMux) -> None:
        """A stream to the CLI: only the gateway opens these, only of kind ``cli``.

        Taken at once, so the data that follows the open waits in it; connected
        in the background.
        """
        stream_id = str(frame["stream"])
        if frame["kind"] != "cli":
            await streams.refuse(stream_id, "Only the satellite opens pipes.")
            return
        streams.accept(stream_id)
        self._spawn(self._connect_cli(stream_id, streams))

    async def _connect_cli(self, stream_id: str, streams: StreamMux) -> None:
        try:
            reader, writer = await self.agents.connect_cli()
        except (AgentsUnavailable, OSError) as exc:
            streams.drop(stream_id)
            await streams.refuse(stream_id, str(exc))
            return
        guard = self.agents.guard()
        streams.bridge(stream_id, reader, writer, check=guard, split=guard.split)

    def _spawn(self, work: Coroutine[Any, Any, None]) -> None:
        task = asyncio.create_task(work)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def stop_agents(self) -> None:
        await self.agents.stop()

    async def _run_session(self, read: Any, write: Any) -> None:
        lowlevel = self._server._lowlevel_server
        try:
            await lowlevel.run(read, write, lowlevel.create_initialization_options())
        except Exception:
            logger.exception("An MCP session from the gateway failed")

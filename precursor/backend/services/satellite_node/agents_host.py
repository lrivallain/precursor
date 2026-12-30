"""Agents run on this satellite: its Copilot CLI, driven by the gateway (#703, v3d).

The gateway drives every agent with the Copilot SDK. For an agent that runs
here, its SDK talks to this machine's Copilot CLI through a ``cli`` stream of
the link, so the agent works in a folder of this machine, with this user's
Copilot sign-in, and its shell, files and tools are this machine's. The CLI
starts on the gateway's first ask (``agents.start``), as a TCP server on
loopback with a token of its own, and stops with the satellite.

What the gateway sends the CLI is checked first (``cli_guard``): only the
methods its agents use, a session in a folder whose root lets agents run, and
no MCP server but this satellite's pipe back to the gateway, where the
gateway runs the agent's servers (``precursor``) with its own credentials. The
CLI must check its connection token, and stops with the link.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import secrets
import signal
import socket
from collections.abc import Callable
from pathlib import Path
from typing import Any

from precursor.backend import winproc
from precursor.backend.services.satellite_node import policy
from precursor.backend.services.satellite_node.cli_guard import CliGuard, pipe_command
from precursor.backend.services.satellite_node.tools import clean_env

logger = logging.getLogger(__name__)

START_TIMEOUT_SECONDS = 30.0
TOKEN_PROBE_SECONDS = 5.0


class AgentsUnavailable(RuntimeError):
    """Agents can't run here (no folder allows them, no Copilot CLI): its words."""


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


async def _accepts_without_token(port: int) -> bool:
    """Whether the CLI answers ``connect`` with no token: an old CLI that ignores it."""
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": "connect", "params": {}}).encode()
    try:
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
    except OSError:
        return False
    try:
        writer.write(f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
        await writer.drain()
        header = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), TOKEN_PROBE_SECONDS)
        length = int(header.split(b":", 1)[1].split(b"\r\n", 1)[0].strip())
        reply = json.loads(await reader.readexactly(length))
    except (OSError, ValueError, IndexError, TimeoutError, asyncio.IncompleteReadError):
        return False  # refused, closed or silent: the token is required
    finally:
        writer.close()
    result = reply.get("result") if isinstance(reply, dict) else None
    return isinstance(result, dict) and result.get("ok") is True


def _own_group() -> dict[str, Any]:
    """The CLI leads a process group, so what its agents run stops with it."""
    if os.name == "nt":
        return dict(winproc.no_window())
    return {"start_new_session": True}


async def _end_tree(process: Any, *, force: bool) -> None:
    """Stop the CLI and every process under it (an agent's shell commands)."""
    if not isinstance(process, asyncio.subprocess.Process):
        (process.kill if force else process.terminate)()
        return
    try:
        if os.name == "nt":
            # taskkill /T: on Windows, ending the CLI alone leaves its children.
            await asyncio.to_thread(winproc.kill_tree, process.pid)
        else:
            os.killpg(process.pid, signal.SIGKILL if force else signal.SIGTERM)
    except OSError:
        with contextlib.suppress(ProcessLookupError):
            (process.kill if force else process.terminate)()


class AgentsHost:
    """This satellite's Copilot CLI, started on demand, and its pipes."""

    def __init__(self, data_dir: str | Path) -> None:
        self._data_dir = Path(data_dir)
        self._process: asyncio.subprocess.Process | None = None
        self._port = 0
        self._token = ""
        self._pipes: asyncio.Server | None = None
        self._lock = asyncio.Lock()
        # Set by the link while it is up: opens a pipe stream to the gateway.
        self.open_pipe: Callable[[str, asyncio.StreamReader, asyncio.StreamWriter], Any] | None = (
            None
        )

    def guard(self) -> CliGuard:
        return CliGuard(self._data_dir, self._pipe_port())

    def _pipe_port(self) -> int:
        return int(self._pipes.sockets[0].getsockname()[1]) if self._pipes is not None else 0

    def _agents_allowed(self) -> bool:
        return any(root.agents for root in policy.load(self._data_dir).roots)

    async def start(self) -> dict[str, Any]:
        """Start the CLI if needed; what the gateway needs to reach it."""
        if not self._agents_allowed():
            raise AgentsUnavailable(
                "No shared folder lets agents run on this satellite: turn Agents on "
                "for one in This satellite."
            )
        async with self._lock:
            if self._process is None or self._process.returncode is not None:
                await self._start_cli()
            if self._pipes is None:
                self._pipes = await asyncio.start_server(self._on_pipe, "127.0.0.1", 0)
        return {"token": self._token, "pipe": pipe_command(), "pipe_port": self._pipe_port()}

    async def _start_cli(self) -> None:
        from precursor.backend.services.agents.runtime import runtime_binary_path

        cli = runtime_binary_path()
        if cli is None:
            raise AgentsUnavailable(
                "No Copilot CLI on this satellite's machine: install it (`copilot` on "
                "the PATH, or COPILOT_CLI_PATH)."
            )
        self._port, self._token = _free_port(), secrets.token_urlsafe(24)
        home = self._data_dir / "copilot-home"
        home.mkdir(parents=True, exist_ok=True)
        env = {
            **clean_env(),
            "COPILOT_CONNECTION_TOKEN": self._token,
            "COPILOT_HOME": str(home),
        }
        log = (self._data_dir / "logs").joinpath("copilot-cli.log")
        log.parent.mkdir(parents=True, exist_ok=True)
        with log.open("ab") as out:
            self._process = await asyncio.create_subprocess_exec(
                cli,
                "--headless",
                "--no-auto-update",
                "--port",
                str(self._port),
                stdin=asyncio.subprocess.DEVNULL,
                stdout=out,
                stderr=out,
                env=env,
                cwd=str(home),
                **_own_group(),
            )
        await self._wait_listening()
        if await _accepts_without_token(self._port):
            await self._stop()
            raise AgentsUnavailable(
                "This Copilot CLI doesn't check its connection token: update it before "
                "agents can run here."
            )
        logger.info("Copilot CLI started for the gateway's agents (port %s).", self._port)

    async def _wait_listening(self) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + START_TIMEOUT_SECONDS
        while loop.time() < deadline:
            if self._process is None or self._process.returncode is not None:
                raise AgentsUnavailable("The Copilot CLI stopped as it started: see its log.")
            with contextlib.suppress(OSError):
                _reader, writer = await asyncio.open_connection("127.0.0.1", self._port)
                writer.close()
                return
            await asyncio.sleep(0.2)
        await self._stop()
        raise AgentsUnavailable("The Copilot CLI didn't start in time.")

    async def connect_cli(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        if self._process is None or self._process.returncode is not None:
            raise AgentsUnavailable("The Copilot CLI isn't running here.")
        if not self._agents_allowed():
            raise AgentsUnavailable("No shared folder lets agents run on this satellite now.")
        return await asyncio.open_connection("127.0.0.1", self._port)

    async def _on_pipe(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        """A pipe from the CLI: its first line is the token of the server to reach."""
        try:
            line = await asyncio.wait_for(reader.readline(), 10)
        except (TimeoutError, OSError):
            writer.close()
            return
        token = line.decode("ascii", errors="replace").strip()
        if not token or len(token) > 128 or self.open_pipe is None:
            writer.close()
            return
        await self.open_pipe(token, reader, writer)

    async def stop(self) -> None:
        async with self._lock:  # not while it starts: it would run on, unlinked
            await self._stop()

    async def _stop(self) -> None:
        if self._pipes is not None:
            self._pipes.close()
            self._pipes = None
        process, self._process = self._process, None
        if process is not None and process.returncode is None:
            await _end_tree(process, force=False)
            with contextlib.suppress(TimeoutError, ProcessLookupError):
                await asyncio.wait_for(process.wait(), 10)
            if process.returncode is None:
                await _end_tree(process, force=True)

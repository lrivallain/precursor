"""Agents run on this satellite: its Copilot CLI, driven by the gateway (#703, v3d).

The gateway drives every agent with the Copilot SDK. For an agent that runs
here, its SDK talks to this machine's Copilot CLI through a ``cli`` stream of
the link, so the agent works in a folder of this machine, with this user's
Copilot sign-in, and its shell, files and tools are this machine's. The CLI
starts on the gateway's first ask (``agents.start``), as a TCP server on
loopback with a token of its own, and stops with the satellite.

What the gateway sends the CLI is checked first (``CliGuard``): a session
must work in a folder whose root lets agents run, and the only MCP server it
may start is this satellite's pipe back to the gateway, where the gateway runs
the agent's servers (``precursor``) with its own credentials.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import secrets
import socket
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

from precursor.backend.services.satellite_node import policy
from precursor.backend.services.satellite_node.tools import clean_env

logger = logging.getLogger(__name__)

START_TIMEOUT_SECONDS = 30.0
MAX_MESSAGE_BYTES = 32 * 1024 * 1024
PIPE_MODULE = "precursor.backend.services.satellite_node.pipe"
_SESSION_METHODS = frozenset({"session.create", "session.resume"})


class AgentsUnavailable(RuntimeError):
    """Agents can't run here (no folder allows them, no Copilot CLI): its words."""


def pipe_command() -> list[str]:
    """What the CLI runs for an MCP server the gateway serves (``pipe.py``)."""
    return [sys.executable, "-m", PIPE_MODULE]


def is_pipe_target(value: Any) -> bool:
    """``127.0.0.1:<port>:<token>``, what ``pipe.py`` connects to."""
    if not isinstance(value, str) or len(value) > 200:
        return False
    host, _, rest = value.partition(":")
    port, _, token = rest.partition(":")
    return host == "127.0.0.1" and port.isdigit() and token.isalnum()


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class CliGuard:
    """Checks each JSON-RPC message the gateway sends the CLI (Content-Length framed).

    Passes on whole messages only; raises ``PolicyError`` on one the policy refuses,
    which ends the stream.
    """

    def __init__(self, data_dir: Path) -> None:
        self._data_dir = data_dir
        self._buffer = b""

    def __call__(self, data: bytes) -> bytes:
        self._buffer += data
        passed = bytearray()
        while (end := self._buffer.find(b"\r\n\r\n")) >= 0:
            length = self._length(self._buffer[:end])
            whole = end + 4 + length
            if len(self._buffer) < whole:
                break
            self._check(self._buffer[end + 4 : whole])
            passed += self._buffer[:whole]
            self._buffer = self._buffer[whole:]
        if len(self._buffer) > MAX_MESSAGE_BYTES:
            raise policy.PolicyError("A message to the Copilot CLI is too large.")
        return bytes(passed)

    @staticmethod
    def _length(header: bytes) -> int:
        for line in header.split(b"\r\n"):
            name, _, value = line.partition(b":")
            if name.strip().lower() == b"content-length":
                length = int(value.strip())
                if 0 <= length <= MAX_MESSAGE_BYTES:
                    return length
        raise policy.PolicyError("A message to the Copilot CLI has no valid length.")

    def _check(self, body: bytes) -> None:
        try:
            message = json.loads(body)
        except ValueError as exc:
            raise policy.PolicyError("A message to the Copilot CLI is not JSON.") from exc
        if not isinstance(message, dict) or message.get("method") not in _SESSION_METHODS:
            return
        params = message.get("params")
        params = params if isinstance(params, dict) else {}
        folder = params.get("workingDirectory")
        if not isinstance(folder, str) or not folder:
            raise policy.PolicyError("An agent here needs a folder to work in.")
        policy.locate(policy.load(self._data_dir), folder, agents=True)
        mcp = params.get("mcp")
        servers = mcp.get("servers") if isinstance(mcp, dict) else None
        for name, server in (servers or {}).items():
            _check_server(str(name), server)


def _check_server(name: str, server: Any) -> None:
    """Only the pipe back to the gateway may run here as an MCP server."""
    expected = pipe_command()
    args = list(server.get("args") or []) if isinstance(server, dict) else []
    if (
        not isinstance(server, dict)
        or server.get("command") != expected[0]
        or args[:-1] != expected[1:]
        or not is_pipe_target(args[-1] if args else None)
    ):
        raise policy.PolicyError(
            f"MCP server '{name}' would run a command on this machine: only the "
            "gateway's own servers, through this satellite, may."
        )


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
        return CliGuard(self._data_dir)

    async def start(self) -> dict[str, Any]:
        """Start the CLI if needed; what the gateway needs to reach it."""
        if not any(root.agents for root in policy.load(self._data_dir).roots):
            raise AgentsUnavailable(
                "No shared folder lets agents run on this satellite: turn Agents on "
                "for one in This satellite."
            )
        async with self._lock:
            if self._process is None or self._process.returncode is not None:
                await self._start_cli()
            if self._pipes is None:
                self._pipes = await asyncio.start_server(self._on_pipe, "127.0.0.1", 0)
        pipe_port = self._pipes.sockets[0].getsockname()[1]
        return {"token": self._token, "pipe": pipe_command(), "pipe_port": pipe_port}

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
            )
        await self._wait_listening()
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
        await self.stop()
        raise AgentsUnavailable("The Copilot CLI didn't start in time.")

    async def connect_cli(self) -> tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        if self._process is None or self._process.returncode is not None:
            raise AgentsUnavailable("The Copilot CLI isn't running here.")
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
        if self._pipes is not None:
            self._pipes.close()
            self._pipes = None
        process, self._process = self._process, None
        if process is not None and process.returncode is None:
            process.terminate()
            with contextlib.suppress(TimeoutError, ProcessLookupError):
                await asyncio.wait_for(process.wait(), 10)
            if process.returncode is None:
                process.kill()

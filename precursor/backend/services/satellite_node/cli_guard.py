"""What the gateway may ask this satellite's Copilot CLI (ADR-0003, #703, v3d).

The CLI's server answers hundreds of JSON-RPC methods, some of which run a
command, start an MCP server, install a plugin or move a session to another
folder. The gateway's agents use a handful: only those pass, and for the two
that create a session, only the keys the gateway's Copilot SDK sends, each
checked (the folder lets agents run; the only MCP server is the pipe back).

Every message the gateway sends is read whole (Content-Length framed). A
refused request is answered with a JSON-RPC error, so the gateway's other
agents on this satellite carry on; a message that can't be read ends the
stream.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

from precursor.backend.services.satellite_node import policy

MAX_MESSAGE_BYTES = 32 * 1024 * 1024
PIPE_MODULE = "precursor.backend.services.satellite_node.pipe"
# What the gateway's Copilot SDK sends for everything its agents do: start,
# create or resume, send, abort, switch model, read the timeline, compact,
# rewind, detach, delete, list models. Recorded from the SDK itself.
ALLOWED_METHODS = frozenset(
    {
        "connect",
        "ping",
        "models.list",
        "session.create",
        "session.resume",
        "session.send",
        "session.abort",
        "session.model.switchTo",
        "session.getMessages",
        "session.history.compact",
        "session.history.previewRewind",
        "session.history.rewind",
        "session.detach",
        "session.delete",
    }
)
_SESSION_METHODS = frozenset({"session.create", "session.resume"})
# The keys of a session the SDK sends, and those of its nested settings: no
# extra folders, hooks or plugins from disk, sandbox or permission rules.
_SCALARS = (str, bool, int, float, type(None))
_NESTED_KEYS: dict[str, frozenset[str]] = {
    "inference": frozenset({"reasoningEffort", "contextTier"}),
    "systemMessage": frozenset({"mode", "content"}),
    "permissions": frozenset({"request"}),
    "interaction": frozenset(
        {"requestElicitation", "requestExitPlanMode", "requestAutoModeSwitch"}
    ),
    "hooks": frozenset({"hasHandlers"}),
    "events": frozenset({"includeSubAgentStreamingEvents"}),
    "filesystem": frozenset({"trackFileChanges"}),
}
_SESSION_KEYS = frozenset({"sessionId", "model", "workingDirectory", "mcp", *_NESTED_KEYS})
_PIPE_SERVER_KEYS = frozenset({"type", "command", "args", "tools"})


class Refused(Exception):
    """A request the satellite won't pass on; its message goes back as the error."""


def pipe_command() -> list[str]:
    """What the CLI runs for an MCP server the gateway serves (``pipe.py``).

    Isolated (``-I``): the folder the agent works in, which it can write, is
    not on its import path, and no ``PYTHON*`` variable applies.
    """
    return [sys.executable, "-I", "-m", PIPE_MODULE]


def _scalars(name: str, value: Any) -> None:
    if not isinstance(value, dict) or set(value) - _NESTED_KEYS[name]:
        raise Refused(f"'{name}' has settings an agent here can't have.")
    if not all(isinstance(v, _SCALARS) for v in value.values()):
        raise Refused(f"'{name}' has settings an agent here can't have.")


class CliGuard:
    """One stream's check: whole messages in, what to pass and what to answer out."""

    def __init__(self, data_dir: Path, pipe_port: int) -> None:
        self._data_dir = data_dir
        self._pipe_port = pipe_port
        self._buffer = bytearray()

    def __call__(self, data: bytes) -> tuple[bytes, bytes]:
        """``(to the CLI, back to the gateway)``; raises ``PolicyError`` to end the stream."""
        self._buffer += data
        passed, answered = bytearray(), bytearray()
        while (end := self._buffer.find(b"\r\n\r\n")) >= 0:
            whole = end + 4 + self._length(bytes(self._buffer[:end]))
            if len(self._buffer) < whole:
                break
            raw = bytes(self._buffer[:whole])
            message = self._parse(raw[end + 4 :])
            del self._buffer[:whole]
            try:
                self._check(message)
            except (Refused, policy.PolicyError) as exc:
                if "id" in message:
                    answered += _error(message["id"], str(exc))
                continue  # a refused notification is dropped
            passed += raw
        if len(self._buffer) > MAX_MESSAGE_BYTES:
            raise policy.PolicyError("A message to the Copilot CLI is too large.")
        return bytes(passed), bytes(answered)

    @staticmethod
    def _length(header: bytes) -> int:
        lengths = [
            value.strip()
            for name, _, value in (line.partition(b":") for line in header.split(b"\r\n"))
            if name.strip().lower() == b"content-length"
        ]
        if len(lengths) != 1 or not lengths[0].isdigit():
            raise policy.PolicyError("A message to the Copilot CLI has no valid length.")
        length = int(lengths[0])
        if length > MAX_MESSAGE_BYTES:
            raise policy.PolicyError("A message to the Copilot CLI is too large.")
        return length

    @staticmethod
    def _parse(body: bytes) -> dict[str, Any]:
        try:
            message = json.loads(body)
        except ValueError as exc:
            raise policy.PolicyError("A message to the Copilot CLI is not JSON.") from exc
        if not isinstance(message, dict):
            raise policy.PolicyError("A message to the Copilot CLI is not a single request.")
        return message

    def _check(self, message: dict[str, Any]) -> None:
        method = message.get("method")
        if method is None:
            return  # the gateway answering the CLI (a permission, a hook)
        if method not in ALLOWED_METHODS:
            raise Refused(f"'{method}' isn't allowed on this satellite.")
        if method in _SESSION_METHODS:
            params = message.get("params")
            self._check_session(params if isinstance(params, dict) else {})

    def _check_session(self, params: dict[str, Any]) -> None:
        unknown = set(params) - _SESSION_KEYS
        if unknown:
            raise Refused(f"A session here can't set {', '.join(sorted(unknown))}.")
        folder = params.get("workingDirectory")
        if not isinstance(folder, str) or not folder:
            raise Refused("An agent here needs a folder to work in.")
        policy.locate(policy.load(self._data_dir), folder, agents=True)
        for name in _NESTED_KEYS:
            if name in params:
                _scalars(name, params[name])
        if "mcp" in params:
            self._check_mcp(params["mcp"])

    def _check_mcp(self, mcp: Any) -> None:
        if not isinstance(mcp, dict) or set(mcp) - {"servers", "envValueMode"}:
            raise Refused("A session here can only have the gateway's MCP servers.")
        servers = mcp.get("servers") or {}
        if not isinstance(servers, dict):
            raise Refused("A session here can only have the gateway's MCP servers.")
        for name, server in servers.items():
            self._check_server(str(name), server)

    def _check_server(self, name: str, server: Any) -> None:
        """Only the pipe back to the gateway, exactly, may run here as an MCP server."""
        expected = pipe_command()
        args = server.get("args") if isinstance(server, dict) else None
        if (
            not isinstance(server, dict)
            or set(server) - _PIPE_SERVER_KEYS
            or server.get("type") != "stdio"
            or server.get("command") != expected[0]
            or not isinstance(args, list)
            or args[:-1] != expected[1:]
            or not self._is_own_pipe(args[-1] if args else None)
            or server.get("tools") not in (None, ["*"])
        ):
            raise Refused(
                f"MCP server '{name}' would run a command on this machine: only the "
                "gateway's own servers, through this satellite, may."
            )

    def _is_own_pipe(self, value: Any) -> bool:
        """``127.0.0.1:<this satellite's pipe port>:<token>``."""
        if not isinstance(value, str) or len(value) > 200:
            return False
        host, _, rest = value.partition(":")
        port, _, token = rest.partition(":")
        return host == "127.0.0.1" and port == str(self._pipe_port) and token.isalnum()


def _error(request_id: Any, text: str) -> bytes:
    body = json.dumps(
        {"jsonrpc": "2.0", "id": request_id, "error": {"code": -32600, "message": text}}
    ).encode()
    return f"Content-Length: {len(body)}\r\n\r\n".encode() + body

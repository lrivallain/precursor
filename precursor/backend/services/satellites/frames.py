"""The frames a satellite and its gateway exchange over their WebSocket.

Text frames, one JSON object each, with a ``type``:

- ``hello`` (satellite to gateway, first): ``name``, ``version``, ``policy``,
  ``agents`` (``{"cli": bool}``: whether a Copilot CLI is there for agents),
  ``replay`` and ``boot_id`` (a call sent again with its id is answered from
  the satellite's journal, as long as that process runs).
- ``token`` (gateway to satellite): a fresh tunnel connect ``token`` and its
  ``expires_at``, so the satellite still passes the relay after 24 hours.
- ``open`` / ``close`` (gateway to satellite): start or end MCP session
  ``session``.
- ``mcp`` (both ways): one JSON-RPC ``message`` of MCP session ``session``.
- ``call`` / ``reply`` (gateway to satellite, and back): a small request
  ``method`` with ``params`` by ``id``, and its ``result`` or ``error``.
- ``stream_open`` / ``stream_data`` / ``stream_close`` (both ways): a byte
  stream ``stream`` of a ``kind`` (``cli``: the gateway reaches the satellite's
  Copilot CLI; ``pipe``: the satellite reaches an MCP server the gateway runs
  for an agent there, by its ``token``), its base64 ``data``, its end.
"""

from __future__ import annotations

import json
import re
from typing import Any

# Close codes: a satellite stops retrying on REVOKED (signed out on the gateway).
REVOKED_CLOSE_CODE = 4401
PROTOCOL_CLOSE_CODE = 4400
REPLACED_CLOSE_CODE = 4409
# A tool result is capped well below this on the satellite (``policy``).
MAX_FRAME_BYTES = 8 * 1024 * 1024
FRAME_TYPES = frozenset(
    {
        "hello",
        "token",
        "open",
        "close",
        "mcp",
        "call",
        "reply",
        "stream_open",
        "stream_data",
        "stream_close",
    }
)
STREAM_KINDS = frozenset({"cli", "pipe"})
_SESSION_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
_NEEDS_SESSION = frozenset({"open", "close", "mcp"})
_NEEDS_STREAM = frozenset({"stream_open", "stream_data", "stream_close"})


class FrameError(ValueError):
    """A frame that doesn't follow the protocol; the connection is closed on it."""


def encode(kind: str, /, **fields: Any) -> str:
    if kind not in FRAME_TYPES:
        raise FrameError(f"Unknown frame type {kind!r}")
    return json.dumps({"type": kind, **fields}, separators=(",", ":"))


def _id(frame: dict[str, Any], key: str) -> bool:
    value = frame.get(key)
    return isinstance(value, str) and bool(_SESSION_RE.match(value))


def _check_extended(kind: str, frame: dict[str, Any]) -> None:
    """The calls and streams of agents run on a satellite (#703, v3d)."""
    if kind in _NEEDS_STREAM and not _id(frame, "stream"):
        raise FrameError("Frame has no valid stream id")
    if kind == "stream_open" and frame.get("kind") not in STREAM_KINDS:
        raise FrameError("Stream frame has an unknown kind")
    if kind == "stream_data" and not isinstance(frame.get("data"), str):
        raise FrameError("Stream frame has no data")
    if kind in ("call", "reply") and not _id(frame, "id"):
        raise FrameError("Call frame has no valid id")
    if kind == "call" and not isinstance(frame.get("method"), str):
        raise FrameError("Call frame has no method")


def decode(text: str | bytes) -> dict[str, Any]:
    """Parse and check one frame."""
    if len(text) > MAX_FRAME_BYTES:
        raise FrameError("Frame too large")
    try:
        frame = json.loads(text)
    except (ValueError, UnicodeDecodeError) as exc:
        raise FrameError("Frame is not JSON") from exc
    if not isinstance(frame, dict):
        raise FrameError("Frame is not an object")
    kind = frame.get("type")
    if kind not in FRAME_TYPES:
        raise FrameError(f"Unknown frame type {kind!r}")
    if kind in _NEEDS_SESSION:
        session = frame.get("session")
        if not isinstance(session, str) or not _SESSION_RE.match(session):
            raise FrameError("Frame has no valid session id")
    if kind == "mcp" and not isinstance(frame.get("message"), dict):
        raise FrameError("MCP frame has no message")
    _check_extended(kind, frame)
    if kind == "hello" and not isinstance(frame.get("name"), str):
        raise FrameError("Hello frame has no name")
    if kind == "token" and not isinstance(frame.get("token"), str):
        raise FrameError("Token frame has no token")
    return frame

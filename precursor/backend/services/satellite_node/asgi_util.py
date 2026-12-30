"""Small ASGI helpers shared by the satellite's own HTTP surfaces (area, local API)."""

from __future__ import annotations

import json
from typing import Any
from urllib.parse import urlsplit

Scope = dict[str, Any]
MAX_BODY = 256 * 1024
UNSAFE = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_BASE_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"cache-control", b"no-store"),
    # Nobody frames these (ADR-0003 §16 as amended by #726).
    (b"x-frame-options", b"DENY"),
    (b"content-security-policy", b"frame-ancestors 'none'"),
    # A page that opened the confirmation window keeps no handle on it: it
    # can't navigate it to another proposal while the user reads this one.
    (b"cross-origin-opener-policy", b"same-origin"),
]


def header(scope: Scope, name: bytes) -> str:
    for key, value in scope.get("headers") or ():
        if key.lower() == name:
            return str(value.decode("latin-1"))
    return ""


def host_name(scope: Scope) -> str:
    raw = header(scope, b"host").strip().lower()
    try:
        return (urlsplit(f"//{raw}").hostname or "") if raw else ""
    except ValueError:
        return ""


def same_origin_change(scope: Scope, origin: str, marker: bytes) -> bool:
    """A change from a page on ``origin`` itself: exact ``Origin``, a header a
    cross-site form can't send, and no cross-site ``Sec-Fetch-Site``."""
    if header(scope, b"origin") != origin or not header(scope, marker):
        return False
    return header(scope, b"sec-fetch-site") in ("", "same-origin")


async def respond(
    send: Any, status: int, body: bytes, content_type: str, extra: list[Any] | None = None
) -> None:
    headers = [(b"content-type", content_type.encode()), *_BASE_HEADERS, *(extra or [])]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


async def send_json(send: Any, status: int, payload: object) -> None:
    await respond(send, status, json.dumps(payload).encode(), "application/json")


async def read_json(receive: Any) -> object:
    body = b""
    while True:
        message = await receive()
        if message["type"] != "http.request":
            raise ValueError("The request ended early.")
        body += message.get("body", b"")
        if len(body) > MAX_BODY:
            raise ValueError("The request is too large.")
        if not message.get("more_body", False):
            break
    return json.loads(body or b"null")

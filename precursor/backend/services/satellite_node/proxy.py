"""The gateway's UI on the satellite's loopback port (ADR-0003, v2).

A pure ASGI app (like the remote access gate) relaying each request over HTTPS
to the gateway's tunnel address, with the satellite's session cookie and its
current connect token. Bodies stream both ways, so server-sent events reach
the page as they come.

It injects credentials, so it only serves requests that are plainly local: a
loopback ``Host`` and no foreign ``Origin`` (a DNS-rebinding page is refused).
It never adds CORS headers, never forwards the browser's own cookies, and
never lets the gateway's ``Set-Cookie`` through. At the gateway, every request
is remote (the tunnel adds forwarding headers): the UI has a phone's rights.
"""

from __future__ import annotations

import asyncio
import contextlib
import html
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx

from precursor.backend.services.remote_access.classify import (
    addresses_loopback,
    origin_is_loopback,
)
from precursor.backend.services.remote_access.gate import COOKIE_NAME
from precursor.backend.services.satellite_node.area import PREFIX as AREA_PREFIX
from precursor.backend.services.satellite_node.area import SatelliteArea, on_socket
from precursor.backend.services.satellite_node.config import SatelliteConfig
from precursor.backend.services.satellite_node.local_api import SatelliteLocalApi

logger = logging.getLogger(__name__)

Scope = dict[str, Any]
ASGIApp = Callable[[Scope, Any, Any], Awaitable[None]]
# Answered by a satellite's proxy only: the gateway's page finds its area here.
PROBE_PATH = "/_satellite-probe"
# Hop-by-hop headers, and what the proxy sets itself.
_DROP_REQUEST = frozenset(
    {
        b"host",
        b"cookie",
        b"connection",
        b"keep-alive",
        b"proxy-authorization",
        b"proxy-connection",
        b"te",
        b"trailer",
        b"transfer-encoding",
        b"upgrade",
        b"x-tunnel-authorization",
    }
)
_DROP_RESPONSE = frozenset(
    {
        "set-cookie",
        "x-frame-options",
        "connection",
        "keep-alive",
        "proxy-authenticate",
        "trailer",
        "transfer-encoding",
        "upgrade",
    }
)
_TIMEOUT = httpx.Timeout(connect=15.0, read=None, write=60.0, pool=None)
# A page on another site may load this address in a frame (a navigation, no
# Origin), then trick clicks into it: only this address may frame itself.
_NO_FOREIGN_FRAMES = [
    (b"x-frame-options", b"SAMEORIGIN"),
    (b"content-security-policy", b"frame-ancestors 'self'"),
]


def _page(title: str, body: str) -> bytes:
    return (
        '<!doctype html><html><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{html.escape(title)}</title></head>"
        '<body style="font-family:system-ui;max-width:34rem;margin:3rem auto;padding:0 1rem">'
        f"<h1>{html.escape(title)}</h1><p>{body}</p></body></html>"
    ).encode()


UNREACHABLE = _page(
    "The gateway can't be reached",
    "This satellite can't reach its gateway right now: it may be off, its tunnel "
    "stopped, or this machine offline. This page works again as soon as it is back.",
)
SIGNED_OUT = _page(
    "This satellite was signed out",
    "The gateway no longer knows this satellite. On the gateway, open "
    "<strong>Remote access</strong>, add the satellite again, and run the pair "
    "command it shows on this machine.",
)
RELAY_REFUSED = _page(
    "The tunnel refused this satellite",
    "The gateway's tunnel didn't accept this satellite's access token, which may "
    "have run out after a long time offline. Pair the satellite again from the gateway.",
)
NOT_HERE = _page(
    "Not on this address",
    "This satellite's own settings open on an address of their own: use "
    "<em>This satellite</em> in the settings.",
)
FORBIDDEN = _page(
    "Not from here",
    "This address serves Precursor only to pages opened on this machine.",
)


def _forward_headers(scope: Scope, cfg: SatelliteConfig) -> list[tuple[bytes, bytes]]:
    headers = [(k, v) for k, v in scope.get("headers") or () if k.lower() not in _DROP_REQUEST]
    headers.append((b"cookie", f"{COOKIE_NAME}={cfg.session_token}".encode("latin-1")))
    headers.append((b"x-tunnel-authorization", f"tunnel {cfg.connect_token}".encode("latin-1")))
    return headers


def _response_headers(response: httpx.Response, cfg: SatelliteConfig) -> list[tuple[bytes, bytes]]:
    out = []
    for name, value in response.headers.raw:
        lowered = name.decode("latin-1").lower()
        if lowered in _DROP_RESPONSE:
            continue
        if lowered == "location":
            value = _local_location(value.decode("latin-1"), cfg).encode("latin-1")
        out.append((name, value))
    return out


def _local_location(location: str, cfg: SatelliteConfig) -> str:
    """A redirect to the gateway's own address stays on this one; any other is left alone."""
    if location == cfg.url or location.startswith(cfg.url + "/"):
        return location[len(cfg.url) :] or "/"
    return location


def _page_for(response: httpx.Response, path: str, cfg: SatelliteConfig) -> bytes | None:
    """Our own page instead of the gateway's answer, for a page load that can't work."""
    if path.startswith("/api/"):
        return None  # the SPA reads API errors itself
    if response.status_code == 401:
        return SIGNED_OUT
    location = response.headers.get("location", "")
    if response.is_redirect and location and not location.startswith(("/", cfg.url)):
        return RELAY_REFUSED  # the relay sends unauthenticated visitors to a sign-in
    return None


async def _send_page(send: Any, status: int, body: bytes) -> None:
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"text/html; charset=utf-8"),
                (b"cache-control", b"no-store"),
                *_NO_FOREIGN_FRAMES,
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def _header(scope: Scope, name: bytes) -> str:
    for key, value in scope.get("headers") or ():
        if key.lower() == name:
            return str(value.decode("latin-1"))
    return ""


def _same_site(scope: Scope) -> bool:
    """A page served by this very address, or a plain navigation to it.

    Any loopback origin isn't enough: a page on another local port (a dev
    server the gateway's CORS list happens to allow) must not drive the
    gateway with this satellite's credentials.
    """
    origin = _header(scope, b"origin")
    if origin and origin != f"http://{_header(scope, b'host')}":
        return False
    site = _header(scope, b"sec-fetch-site")
    mode = _header(scope, b"sec-fetch-mode")
    return not (site == "cross-site" and mode != "navigate")


async def _until_disconnect(receive: Any, body_read: asyncio.Event) -> None:
    """Wait for the browser to leave; ``receive`` is the body's until it is read."""
    await body_read.wait()
    while (await receive())["type"] != "http.disconnect":
        pass


async def _request_body(receive: Any, body_read: asyncio.Event) -> AsyncIterator[bytes]:
    try:
        while True:
            message = await receive()
            if message["type"] != "http.request":
                return
            chunk = message.get("body", b"")
            if chunk:
                yield chunk
            if not message.get("more_body", False):
                return
    finally:
        body_read.set()


async def _pump(response: httpx.Response, send: Any) -> None:
    try:
        async for chunk in response.aiter_raw():
            await send({"type": "http.response.body", "body": chunk, "more_body": True})
        await send({"type": "http.response.body", "body": b""})
    except httpx.HTTPError as exc:
        logger.info("The gateway's answer broke off: %s", exc)


class SatelliteProxy:
    """The ASGI app; ``config`` gives the live pairing (renewed tokens apply at once)."""

    def __init__(
        self,
        config: Callable[[], SatelliteConfig],
        client: httpx.AsyncClient | None = None,
        area: SatelliteArea | None = None,
        area_url: str = "",
        local_api: SatelliteLocalApi | None = None,
    ) -> None:
        self._config = config
        self._client = client or httpx.AsyncClient(timeout=_TIMEOUT, trust_env=False)
        # The satellite's own area, on its own socket (ADR-0003 §16), and its address.
        self._area = area
        self._area_url = area_url
        # Its settings for the gateway's UI here, answered on this origin (#726).
        self._local_api = local_api

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            return
        if not addresses_loopback(scope):
            await _send_page(send, 403, FORBIDDEN)
            return
        if self._area is not None and on_socket(scope, self._area.host):
            await self._area(scope, receive, send)
            return
        if not (origin_is_loopback(scope) and _same_site(scope)):
            await _send_page(send, 403, FORBIDDEN)
            return
        if await self._local(scope, receive, send):
            return
        path = (scope.get("raw_path") or scope["path"].encode()).decode("latin-1")
        if not path.startswith("/"):
            # Joined to the gateway's address below: "@other.host/x" would move it.
            await send({"type": "http.response.start", "status": 400, "headers": []})
            await send({"type": "http.response.body", "body": b""})
            return
        await self._until_gone(scope, receive, send, path)

    async def _local(self, scope: Scope, receive: Any, send: Any) -> bool:
        """Paths the satellite answers itself on the gateway's origin; never relayed.

        The probe tells the gateway's page it runs through a satellite, and
        where its area is (``null`` without one). ``/_satellite-api/`` is its settings for the native
        tab (read, narrow, propose). The area's own paths are only served on
        its origin.
        """
        path = scope.get("path", "")
        if self._local_api is not None and self._local_api.handles(path):
            await self._local_api(scope, receive, send)
            return True
        if path == PROBE_PATH and (self._area is not None or self._local_api is not None):
            # No area (no IPv6 here): the tab still reads, narrows and pauses.
            area = self._area_url if self._area is not None else None
            body = json.dumps({"satellite": self._config().name, "area": area})
            await send(
                {
                    "type": "http.response.start",
                    "status": 200,
                    "headers": [
                        (b"content-type", b"application/json"),
                        (b"cache-control", b"no-store"),
                    ],
                }
            )
            await send({"type": "http.response.body", "body": body.encode()})
            return True
        if path == AREA_PREFIX or path.startswith(f"{AREA_PREFIX}/"):
            await _send_page(send, 404, NOT_HERE)
            return True
        return False

    async def _until_gone(self, scope: Scope, receive: Any, send: Any, path: str) -> None:
        """Relay the exchange, ended as soon as the browser leaves.

        From the request to the last byte of the answer: a tab closed while the
        gateway thinks, or during an event stream that never ends, must not
        leave its request open (each holds a pooled connection, and a stop).
        """
        body_read = asyncio.Event()
        relaying = asyncio.create_task(self._relay(scope, receive, send, path, body_read))
        leaving = asyncio.create_task(_until_disconnect(receive, body_read))
        try:
            await asyncio.wait({relaying, leaving}, return_when=asyncio.FIRST_COMPLETED)
            if relaying.done() and not relaying.cancelled() and relaying.exception():
                logger.warning("Relaying %s failed", path, exc_info=relaying.exception())
        finally:
            for task in (relaying, leaving):
                task.cancel()
            for task in (relaying, leaving):
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task

    async def _relay(
        self, scope: Scope, receive: Any, send: Any, path: str, body_read: asyncio.Event
    ) -> None:
        cfg = self._config()
        query = scope.get("query_string") or b""
        url = f"{cfg.url}{path}" + (f"?{query.decode('latin-1')}" if query else "")
        method = scope["method"]
        body = None
        if method in ("GET", "HEAD", "OPTIONS"):
            body_read.set()
        else:
            body = _request_body(receive, body_read)
        request = self._client.build_request(
            method, url, headers=_forward_headers(scope, cfg), content=body
        )
        try:
            response = await self._client.send(request, stream=True)
        except httpx.HTTPError as exc:
            logger.info("The gateway can't be reached: %s", exc)
            await _send_page(send, 502, UNREACHABLE)
            return
        try:
            page = _page_for(response, scope["path"], cfg)
            if page is not None:
                await _send_page(send, 401 if page is SIGNED_OUT else 502, page)
                return
            await send(
                {
                    "type": "http.response.start",
                    "status": response.status_code,
                    "headers": [*_response_headers(response, cfg), *_NO_FOREIGN_FRAMES],
                }
            )
            await _pump(response, send)
        finally:
            await response.aclose()

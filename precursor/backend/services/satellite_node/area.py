"""The satellite's own area (ADR-0003 §16, issue #719).

Served on ``http://localhost:<port>``, while the gateway's UI is relayed on
``http://127.0.0.1:<port>``: two origins for the browser, so a page from the
gateway can link here but can't call this API. The page (``satellite.html``)
and its assets come from this machine's own install, never from the gateway,
and nothing here is relayed.

A change needs this page's exact origin, a header a cross-site form can't
send, and no cross-site ``Sec-Fetch-Site``.
"""

from __future__ import annotations

import json
import mimetypes
import posixpath
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote

from precursor.backend.frontend_assets import frontend_dist_dir
from precursor.backend.services.loop_lock import LoopLock
from precursor.backend.services.satellite_node import policy
from precursor.backend.services.satellite_node.runtime_state import read_link_state

if TYPE_CHECKING:
    from precursor.backend.services.satellite_node.link import SatelliteLink

Scope = dict[str, Any]
PREFIX = "/_satellite"
API = f"{PREFIX}/api"
PAGE = "satellite.html"
AREA_HEADER = b"x-satellite-area"
_MAX_BODY = 256 * 1024
_NOT_HERE = frozenset({"/sw.js", "/manifest.webmanifest"})
_UNSAFE = frozenset({"POST", "PUT", "PATCH", "DELETE"})
_SECURITY_HEADERS = [
    (b"x-frame-options", b"SAMEORIGIN"),
    (b"content-security-policy", b"frame-ancestors 'self'"),
    (b"x-content-type-options", b"nosniff"),
    (b"cache-control", b"no-store"),
]


def _header(scope: Scope, name: bytes) -> str:
    for key, value in scope.get("headers") or ():
        if key.lower() == name:
            return str(value.decode("latin-1"))
    return ""


def area_url(port: int) -> str:
    return f"http://localhost:{port}{PREFIX}/"


def is_area_host(scope: Scope) -> bool:
    """A request addressed to ``localhost`` (with or without a port)."""
    host = _header(scope, b"host").strip().lower()
    return host == "localhost" or host.startswith("localhost:")


async def _respond(
    send: Any, status: int, body: bytes, content_type: str, extra: list[Any] | None = None
) -> None:
    headers = [(b"content-type", content_type.encode()), *_SECURITY_HEADERS, *(extra or [])]
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


async def _json(send: Any, status: int, payload: object) -> None:
    await _respond(send, status, json.dumps(payload).encode(), "application/json")


async def _read_json(receive: Any) -> object:
    body = b""
    while True:
        message = await receive()
        if message["type"] != "http.request":
            raise ValueError("The request ended early.")
        body += message.get("body", b"")
        if len(body) > _MAX_BODY:
            raise ValueError("The request is too large.")
        if not message.get("more_body", False):
            break
    return json.loads(body or b"null")


def _own_page(scope: Scope, port: int) -> bool:
    """A change sent by this area's page, not by another site or the gateway's UI."""
    origin = _header(scope, b"origin")
    if origin != f"http://localhost:{port}":
        return False
    if not _header(scope, AREA_HEADER):
        return False
    return _header(scope, b"sec-fetch-site") in ("", "same-origin")


class SatelliteArea:
    """The area's ASGI app, for requests ``is_area_host`` sends here."""

    def __init__(self, link: SatelliteLink, data_dir: str | Path, port: int) -> None:
        self._link = link
        self._data_dir = data_dir
        self._port = port
        self._saving = LoopLock()

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        path = scope.get("path", "")
        method = scope.get("method", "GET")
        if path.startswith(f"{API}/"):
            if method in _UNSAFE and not _own_page(scope, self._port):
                await _json(send, 403, {"detail": "Only this satellite's own page may change it."})
                return
            await self._api(path[len(API) :], method, receive, send)
            return
        if path in (PREFIX, f"{PREFIX}/"):
            await self._static(PAGE, send)
            return
        if path in _NOT_HERE:
            # A worker registered here when this origin still relayed the
            # gateway's UI (before #719) would answer for the area: a 404 for
            # its script makes the browser drop it.
            await _respond(send, 404, b"Not found", "text/plain")
            return
        asset = _built_file(path) if method == "GET" and not path.startswith(PREFIX) else None
        if asset is not None:
            await _serve_file(asset, send)
            return
        # Anything else on localhost is the gateway's UI: on its own origin.
        query = scope.get("query_string") or b""
        target = f"http://127.0.0.1:{self._port}{path}" + (
            f"?{query.decode('latin-1')}" if query else ""
        )
        await _respond(send, 302, b"", "text/plain", [(b"location", target.encode("latin-1"))])

    async def _static(self, relative: str, send: Any) -> None:
        file = _dist_file(relative)
        if file is None:
            await _respond(send, 404, b"Not found", "text/plain")
            return
        await _serve_file(file, send)

    async def _api(self, route: str, method: str, receive: Any, send: Any) -> None:
        try:
            if route == "/state" and method == "GET":
                await _json(send, 200, self.state())
            elif route == "/policy" and method == "PUT":
                await self._save(receive, send)
            elif route == "/check-path" and method == "POST":
                raw = await _read_json(receive)
                path = raw.get("path") if isinstance(raw, dict) else None
                await _json(send, 200, {"problem": policy.check_folder(str(path or ""))})
            elif route == "/pause" and method == "POST":
                try:
                    await self._link.pause()
                except OSError as exc:
                    detail = f"Paused, but it couldn't be saved ({exc}): a restart shares again."
                    await _json(send, 500, {"detail": detail})
                    return
                await _json(send, 200, self.state())
            elif route == "/resume" and method == "POST":
                try:
                    self._link.resume()
                except OSError as exc:
                    await _json(
                        send, 500, {"detail": f"Still paused: it couldn't be saved ({exc})."}
                    )
                    return
                await _json(send, 200, self.state())
            else:
                await _json(send, 404, {"detail": "Not found"})
        except policy.PolicyError as exc:
            await _json(send, 422, {"detail": str(exc)})
        except ValueError as exc:
            await _json(send, 400, {"detail": str(exc) or "Invalid JSON."})

    async def _save(self, receive: Any, send: Any) -> None:
        """Save the policy, unless the file changed since the page read it."""
        body = await _read_json(receive)
        if not isinstance(body, dict) or "policy" not in body:
            raise ValueError("Send the policy and the version it was read at.")
        async with self._saving:
            if body.get("version") != policy.file_version(self._data_dir):
                detail = (
                    "The policy changed elsewhere since this page loaded it: reload and try again."
                )
                await _json(send, 409, {"detail": detail})
                return
            policy.save(self._data_dir, body["policy"])
        await _json(send, 200, self.state())

    def state(self) -> dict[str, Any]:
        cfg = self._link.config
        link = read_link_state(self._data_dir)
        current, problem = policy.read_for_edit(self._data_dir)
        return {
            "name": cfg.name,
            "gateway": cfg.url,
            "connected": bool(link and link.connected),
            "paused": cfg.paused,
            "policy": current,
            "policy_error": problem,
            "policy_version": policy.file_version(self._data_dir),
            "policy_file": str(policy.path_in(self._data_dir)),
            "gateway_ui": f"http://127.0.0.1:{self._port}/",
        }


def _dist_file(relative: str) -> Path | None:
    """A file of the built frontend, never outside it."""
    dist = frontend_dist_dir()
    clean = posixpath.normpath(unquote(relative))
    if dist is None or clean.startswith((".", "/")) or ".." in clean.split("/"):
        return None
    file = (dist / clean).resolve()
    return file if file.is_file() and file.is_relative_to(dist.resolve()) else None


def _built_file(path: str) -> Path | None:
    """A built file the area's page loads (scripts, styles, icons); never an HTML entry."""
    if path.endswith(".html") or path in ("", "/"):
        return None
    return _dist_file(path.lstrip("/"))


async def _serve_file(file: Path, send: Any) -> None:
    kind = mimetypes.guess_type(file.name)[0] or "application/octet-stream"
    await _respond(send, 200, file.read_bytes(), kind)

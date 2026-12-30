"""The satellite's own area (ADR-0003 §16, issue #719).

Served on the *other* loopback family than the gateway's UI, on the same
port: ``http://[::1]:<port>`` while the UI is relayed on
``http://127.0.0.1:<port>`` (and the other way round when the UI is bound to
``::1``). An origin the gateway's UI has never been served on: ``localhost``
relayed it before this area existed, so a tab or service worker left from
then would still be same-origin with an area on ``localhost``. The proxy
dispatches by the socket a request came in on, not by its ``Host``.

The page (``satellite.html``) and its assets come from this machine's own
install, never from the gateway, and nothing here is relayed.

A change needs this page's exact origin, a header a cross-site form can't
send, and no cross-site ``Sec-Fetch-Site``.
"""

from __future__ import annotations

import json
import mimetypes
import posixpath
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote, urlsplit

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
# Framing: see `frame_policy` (added per response by the area itself).
_SECURITY_HEADERS = [
    (b"x-content-type-options", b"nosniff"),
    (b"cache-control", b"no-store"),
]


def _header(scope: Scope, name: bytes) -> str:
    for key, value in scope.get("headers") or ():
        if key.lower() == name:
            return str(value.decode("latin-1"))
    return ""


def frame_policy(ui_origin: str) -> bytes:
    """Who may show the area in a frame: itself, and the gateway's UI on this
    machine, whose Settings embed it (the maintainer's choice, ADR-0003 §16).

    That page could trick clicks in the frame (clickjacking): the trade-off
    the ADR records. No other site may frame it. CSP can't name an IPv6
    literal, so with the UI on ``::1`` the frame is refused and Settings
    links to the area instead.
    """
    if "[" in ui_origin:
        return b"frame-ancestors 'self'"
    return f"frame-ancestors 'self' {ui_origin}".encode("latin-1")


def origin_of(host: str, port: int) -> str:
    return f"http://[{host}]:{port}" if ":" in host else f"http://{host}:{port}"


def area_host_for(ui_host: str) -> str:
    """The loopback address the area listens on: the family the UI doesn't use."""
    return "127.0.0.1" if ":" in ui_host else "::1"


def area_url(area_host: str, port: int) -> str:
    return f"{origin_of(area_host, port)}{PREFIX}/"


def on_socket(scope: Scope, host: str) -> bool:
    """Whether a request came in on the socket bound to ``host``."""
    server = scope.get("server")
    if not server:
        return False
    return str(server[0]).strip("[]") == host


def _host_name(scope: Scope) -> str:
    raw = _header(scope, b"host").strip().lower()
    try:
        return (urlsplit(f"//{raw}").hostname or "") if raw else ""
    except ValueError:
        return ""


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


def _own_page(scope: Scope, origin_expected: str) -> bool:
    """A change sent by this area's page, not by another site or the gateway's UI."""
    origin = _header(scope, b"origin")
    if origin != origin_expected:
        return False
    if not _header(scope, AREA_HEADER):
        return False
    return _header(scope, b"sec-fetch-site") in ("", "same-origin")


class SatelliteArea:
    """The area's ASGI app, for requests that came in on its own socket."""

    def __init__(
        self, link: SatelliteLink, data_dir: str | Path, *, host: str, port: int, ui_origin: str
    ) -> None:
        self._link = link
        self._data_dir = data_dir
        self.host = host
        self._origin = origin_of(host, port)
        self._ui_origin = ui_origin
        self._saving = LoopLock()

    @property
    def ui_origin(self) -> str:
        return self._ui_origin

    @property
    def embeddable(self) -> bool:
        """Whether the gateway's UI here may show the area in a frame (its Settings)."""
        return b"'self' http" in frame_policy(self._ui_origin)

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        policy_header = (b"content-security-policy", frame_policy(self._ui_origin))

        async def framed(message: dict[str, Any]) -> None:
            if message["type"] == "http.response.start":
                message = {**message, "headers": [*message.get("headers", []), policy_header]}
            await send(message)

        await self._serve(scope, receive, framed)

    async def _serve(self, scope: Scope, receive: Any, send: Any) -> None:
        path = scope.get("path", "")
        method = scope.get("method", "GET")
        if _host_name(scope) != self.host:
            # Reached by another name (``localhost`` resolving here): the area
            # answers only on its own origin; the rest is the gateway's UI.
            await self._to_ui(scope, send)
            return
        if path.startswith(f"{API}/"):
            if method in _UNSAFE and not _own_page(scope, self._origin):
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
        await self._to_ui(scope, send)

    async def _to_ui(self, scope: Scope, send: Any) -> None:
        """Anything but the area is the gateway's UI: on its own origin."""
        path = scope.get("path", "")
        query = scope.get("query_string") or b""
        target = f"{self._ui_origin}{path}" + (f"?{query.decode('latin-1')}" if query else "")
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
        current, problem, version = policy.read_for_edit(self._data_dir)
        return {
            "name": cfg.name,
            "gateway": cfg.url,
            "connected": bool(link and link.connected),
            "paused": cfg.paused,
            "policy": current,
            "policy_error": problem,
            "policy_version": version,
            "policy_file": str(policy.path_in(self._data_dir)),
            "gateway_ui": f"{self._ui_origin}/",
            "embeddable": self.embeddable,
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

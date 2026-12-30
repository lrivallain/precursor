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
send, and no cross-site ``Sec-Fetch-Site``. Only this page approves what the
gateway's UI proposes (``/_satellite/confirm``, #726); no page frames it.
"""

from __future__ import annotations

import mimetypes
import posixpath
from pathlib import Path
from typing import Any
from urllib.parse import unquote

from precursor.backend.frontend_assets import frontend_dist_dir
from precursor.backend.services.satellite_node import settings_api
from precursor.backend.services.satellite_node.asgi_util import (
    UNSAFE,
    Scope,
    host_name,
    respond,
    same_origin_change,
    send_json,
)
from precursor.backend.services.satellite_node.settings_service import (
    Conflict,
    SatelliteSettings,
    SaveFailed,
    valid_id,
)

PREFIX = "/_satellite"
API = f"{PREFIX}/api"
CONFIRM = f"{PREFIX}/confirm"
PAGE = "satellite.html"
AREA_HEADER = b"x-satellite-area"
_NOT_HERE = frozenset({"/sw.js", "/manifest.webmanifest"})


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


class SatelliteArea:
    """The area's ASGI app, for requests that came in on its own socket."""

    def __init__(self, settings: SatelliteSettings, *, host: str, port: int) -> None:
        self._settings = settings
        self.host = host
        self.origin = origin_of(host, port)

    @property
    def ui_origin(self) -> str:
        return self._settings.ui_origin

    def confirm_url(self, proposal_id: str) -> str:
        return f"{self.origin}{CONFIRM}?p={proposal_id}"

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        path = scope.get("path", "")
        method = scope.get("method", "GET")
        if host_name(scope) != self.host:
            # Reached by another name (``localhost`` resolving here): the area
            # answers only on its own origin; the rest is the gateway's UI.
            await self._to_ui(scope, send)
            return
        if path.startswith(f"{API}/"):
            if method in UNSAFE and not same_origin_change(scope, self.origin, AREA_HEADER):
                await send_json(
                    send, 403, {"detail": "Only this satellite's own page may change it."}
                )
                return
            await self._api(path[len(API) :], method, receive, send)
            return
        if path in (PREFIX, f"{PREFIX}/", CONFIRM):
            await self._static(PAGE, send)
            return
        if path in _NOT_HERE:
            # A worker registered here when this origin still relayed the
            # gateway's UI (before #719) would answer for the area: a 404 for
            # its script makes the browser drop it.
            await respond(send, 404, b"Not found", "text/plain")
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
        target = f"{self.ui_origin}{path}" + (f"?{query.decode('latin-1')}" if query else "")
        await respond(send, 302, b"", "text/plain", [(b"location", target.encode("latin-1"))])

    async def _static(self, relative: str, send: Any) -> None:
        file = _dist_file(relative)
        if file is None:
            await respond(send, 404, b"Not found", "text/plain")
            return
        await _serve_file(file, send)

    async def _api(self, route: str, method: str, receive: Any, send: Any) -> None:
        if await settings_api.handle(self._settings, route, method, receive, send, "area"):
            return
        parts = route.strip("/").split("/")
        if len(parts) < 2 or parts[0] != "proposals" or not valid_id(parts[1]):
            await send_json(send, 404, {"detail": "Not found"})
            return
        await self._proposal(parts[1], parts[2:], method, send)

    async def _proposal(self, proposal_id: str, rest: list[str], method: str, send: Any) -> None:
        """What the gateway's UI asked, and its answer: only from this page."""
        settings = self._settings
        try:
            if not rest and method == "GET":
                proposal = settings.proposal(proposal_id)
                if proposal is None:
                    await send_json(send, 404, {"detail": "This request is no longer waiting."})
                    return
                await send_json(
                    send,
                    200,
                    {"id": proposal.id, "change": proposal.change.as_dict(), **settings.state()},
                )
            elif rest == ["approve"] and method == "POST":
                await send_json(send, 200, await settings.approve(proposal_id))
            elif rest == ["reject"] and method == "POST":
                settings.reject(proposal_id)
                await send_json(send, 200, settings.state())
            else:
                await send_json(send, 404, {"detail": "Not found"})
        except LookupError as exc:
            await send_json(send, 404, {"detail": str(exc)})
        except Conflict as exc:
            await send_json(send, 409, {"detail": str(exc)})
        except SaveFailed as exc:
            await send_json(send, 500, {"detail": str(exc)})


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
    await respond(send, 200, file.read_bytes(), kind)

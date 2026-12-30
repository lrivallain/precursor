"""The satellite's settings on the gateway UI's origin (ADR-0003 §16, #726).

``/_satellite-api/…`` on ``127.0.0.1:<port>`` is answered by the satellite's
proxy itself, never relayed, so the gateway's UI can have a native This
satellite tab. Everything the gateway runs on that origin can call it
(its bundle, its plugins, its canvases): reading tells it nothing
``list_roots`` doesn't, narrowing only takes rights away, and a change that
widens is only *proposed*: the satellite's own page approves it.

A change still needs that origin exactly, ``X-Client-Id`` (what the app's
pages send) and no cross-site ``Sec-Fetch-Site``, so another site can't
narrow or pause either.
"""

from __future__ import annotations

from typing import Any

from precursor.backend.services.satellite_node import settings_api
from precursor.backend.services.satellite_node.asgi_util import (
    UNSAFE,
    Scope,
    same_origin_change,
    send_json,
)
from precursor.backend.services.satellite_node.settings_service import SatelliteSettings

PREFIX = "/_satellite-api"
CLIENT_HEADER = b"x-client-id"


class SatelliteLocalApi:
    def __init__(self, settings: SatelliteSettings, confirm_url: settings_api.ConfirmUrl) -> None:
        self._settings = settings
        self._confirm_url = confirm_url

    @staticmethod
    def handles(path: str) -> bool:
        return path.startswith(f"{PREFIX}/")

    async def __call__(self, scope: Scope, receive: Any, send: Any) -> None:
        method = scope.get("method", "GET")
        route = scope.get("path", "")[len(PREFIX) :]
        origin = self._settings.ui_origin
        if method in UNSAFE and not same_origin_change(scope, origin, CLIENT_HEADER):
            await send_json(send, 403, {"detail": "Only this window's own pages may change it."})
            return
        handled = await settings_api.handle(
            self._settings, route, method, receive, send, "ui", self._confirm_url
        )
        if not handled:
            await send_json(send, 404, {"detail": "Not found"})

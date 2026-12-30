"""Precursor Manager's "Manage sharing": a satellite's own area in a native window.

The window shows the page the satellite serves on its own origin (ADR-0003
§16); what it adds is the system folder picker, the one thing a browser can't
give the page (a chosen folder's path). Its bridge offers nothing else.
"""

from __future__ import annotations

import importlib
from typing import Any

from precursor.backend import instances, supervisor
from precursor.backend.instances import Instance
from precursor.backend.services.satellite_node.area import area_host_for, area_url


class SharingError(RuntimeError):
    pass


class FolderPicker:
    """The ``js_api`` of the sharing window: a folder dialog, nothing more.

    pywebview hands the page every public attribute of this object, so the
    window stays private (``_window``): a page with it could load any URL or
    run script in the area. And the picker answers only while the window shows
    the area itself, should it ever have been navigated to the gateway's UI.
    """

    def __init__(self, area: str) -> None:
        self._window: Any = None
        self._area = area

    def pick_folder(self) -> str | None:
        webview = importlib.import_module("webview")
        window = self._window
        if window is None or not str(window.get_current_url() or "").startswith(self._area):
            return None
        chosen = window.create_file_dialog(webview.FOLDER_DIALOG)
        return str(chosen[0]) if chosen else None


def area_address(instance: Instance) -> str:
    """The running satellite's own area, or why there is none."""
    if instance.role != instances.SATELLITE:
        raise SharingError(f"{instance.name} is not a satellite.")
    state = supervisor.status(cfg=instance.settings()).state
    if state is None:
        raise SharingError(f"{instance.name} is not running: start it first.")
    return area_url(area_host_for(state.host), state.port)


def open_window(instance: Instance) -> None:
    url = area_address(instance)
    webview = importlib.import_module("webview")
    picker = FolderPicker(url)
    picker._window = webview.create_window(
        f"{instance.name} · This satellite",
        url=url,
        js_api=picker,
        width=760,
        height=640,
        min_size=(560, 420),
    )

"""``precursor quick``: the quick prompt bar, in a pywebview window.

Run on its own, it opens the bar and closes once a prompt is sent (or on
Escape). The tray runs it ``--resident``: started hidden, it shows the bar
each time a ``show`` line comes in on stdin, and writes a JSON line to stdout
for every prompt sent, which the tray turns into a notification. Its stdin
closing (the tray quitting) ends it.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
import webbrowser
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from precursor.backend.manager import window as manager_window
from precursor.backend.quick import api, placement, send

PAGE = "quick.html"
SHOW = "show"
_HEIGHT = 200
_ACCESSORY = 1  # NSApplicationActivationPolicyAccessory: no Dock icon, no menu bar


def event_line(sent: send.Sent, open_after: bool = False) -> str:
    """What the resident window tells the tray about a prompt it sent.

    ``open``: the tray opens the URL, so the browser never inherits this
    process's stdout (the tray's pipe), which would keep it open after we exit.
    """
    return json.dumps(
        {
            "event": "sent",
            "kind": sent.kind,
            "title": sent.title,
            "url": sent.url,
            "instance": sent.instance,
            "open": open_after,
        }
    )


def main(argv: Sequence[str]) -> int:
    parser = argparse.ArgumentParser(
        prog="precursor quick",
        description="Open the quick prompt bar: a new chat or agent on any instance.",
    )
    parser.add_argument("--resident", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args(list(argv))
    if not manager_window.available():
        print(manager_window.missing_deps_message(), file=sys.stderr)
        return 1
    html = manager_window.page(PAGE)
    if html is None:
        print(
            f"The quick prompt's page ({PAGE}) is not built. In a checkout, build the "
            "frontend first: `make build`.",
            file=sys.stderr,
        )
        return 1
    return _run(html, resident=args.resident)


def _report(sent: send.Sent, open_after: bool) -> None:
    print(event_line(sent, open_after), flush=True)


def _open_here(sent: send.Sent, open_after: bool) -> None:
    if open_after:
        webbrowser.open(sent.url)


def _run(html: Path, *, resident: bool) -> int:
    webview = importlib.import_module("webview")
    _as_accessory()
    bridge = api.QuickApi(resident=resident, report=_report if resident else _open_here)
    try:
        window = webview.create_window(
            "Precursor",
            url=str(html),
            js_api=bridge,
            width=api.WIDTH,
            height=_HEIGHT,
            resizable=False,
            frameless=True,
            easy_drag=False,
            on_top=True,
            hidden=True,
            background_color="#0b0d10",
        )
        bridge._attach(window, _yield_focus)
        webview.start(
            lambda: _started(webview, window, resident=resident),
            http_server=True,
            debug=bool(os.environ.get(manager_window.DEBUG_ENV_VAR)),
            **manager_window.gui_kwargs(),
        )
    except Exception as exc:
        print(
            f"Could not open the quick prompt: {exc}{manager_window.backend_hint()}",
            file=sys.stderr,
        )
        return 1
    return 0


def _started(webview: Any, window: Any, *, resident: bool) -> None:
    """Runs once the GUI loop is up, on a thread of pywebview's."""
    if not resident:
        show(webview, window)
        return
    # Starting took the focus from the app in front (pywebview activates the
    # app on its first show, even hidden): give it back.
    _yield_focus()
    for line in sys.stdin:
        if line.strip() != SHOW:
            continue
        try:
            show(webview, window)
        except Exception as exc:
            # Nobody would read stdin any more: end, so the tray's next press
            # starts a fresh window (and tells the user why this one stopped).
            print(f"Could not show the quick prompt: {exc}", file=sys.stderr, flush=True)
            os._exit(1)
    # The tray closed our stdin: it quit, or wants a fresh window.
    window.destroy()


def show(webview: Any, window: Any) -> None:
    """On the screen under the mouse, focused, with an empty prompt."""
    # Cleared before it shows, so the last prompt never flashes.
    window.evaluate_js("window.dispatchEvent(new Event('precursor:quick-show'))")
    placement.place(webview, window, api.WIDTH)
    window.show()


def _as_accessory() -> None:
    """macOS: no Dock icon for a window that lives hidden in the background.

    Set before the GUI starts, and after pywebview's Cocoa module is imported:
    loading it makes the app a regular one (with a Dock icon).
    """
    if sys.platform != "darwin":
        return
    importlib.import_module("webview.platforms.cocoa")
    appkit = importlib.import_module("AppKit")
    appkit.NSApplication.sharedApplication().setActivationPolicy_(_ACCESSORY)


def _yield_focus() -> None:
    """macOS: hand the focus back to the app the shortcut was pressed in."""
    if sys.platform != "darwin":
        return
    appkit = importlib.import_module("AppKit")
    helper = importlib.import_module("PyObjCTools.AppHelper")
    helper.callAfter(appkit.NSApplication.sharedApplication().hide_, None)

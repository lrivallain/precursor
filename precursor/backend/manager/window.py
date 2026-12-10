"""``precursor manager``: the Precursor Manager window (pywebview, #590).

Its own process, never the tray's: pystray and pywebview both want the main
thread on macOS. pywebview serves the built frontend directory on a random
loopback port (``http_server=True``) so ``manager.html`` finds ``/assets``;
the page talks to Python only through ``js_api``, so nothing here is reachable
from a browser.
"""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import os
import sys
from collections.abc import Sequence
from pathlib import Path

from precursor.backend import file_lock, instances
from precursor.backend.frontend_assets import frontend_dist_dir

PAGE = "manager.html"
DEBUG_ENV_VAR = "PRECURSOR_MANAGER_DEBUG"


def available() -> bool:
    """Whether pywebview is installed (the ``tray`` extra)."""
    try:
        return importlib.util.find_spec("webview") is not None
    except (ImportError, ValueError):  # pragma: no cover - defensive
        return False


def missing_deps_message() -> str:
    return (
        "Precursor Manager needs pywebview, part of the `tray` extra.\n"
        'Install it with:  uv tool install --force "precursor-ai[kanban,tray]"\n'
        "  (or, in a checkout:  uv sync --extra tray)"
    )


def page() -> Path | None:
    """The built ``manager.html``, if the frontend was built."""
    dist = frontend_dist_dir()
    found = dist / PAGE if dist is not None else None
    return found if found is not None and found.is_file() else None


def _lock_path() -> Path:
    return instances.root() / "manager.lock"


def main(argv: Sequence[str]) -> int:
    argparse.ArgumentParser(
        prog="precursor manager",
        description="Open Precursor Manager: every instance, its state, and what to do with it.",
    ).parse_args(list(argv))
    if not available():
        print(missing_deps_message(), file=sys.stderr)
        return 1
    html = page()
    if html is None:
        print(
            f"Precursor Manager's page ({PAGE}) is not built. In a checkout, build "
            "the frontend first: `make build`.",
            file=sys.stderr,
        )
        return 1
    # One window at a time: two would each poll and act on the same instances.
    with file_lock.held(_lock_path(), blocking=False) as held:
        if not held:
            print("Precursor Manager is already open.")
            return 0
        return _show(html)


def _show(html: Path) -> int:
    from precursor.backend.manager.api import ManagerApi

    webview = importlib.import_module("webview")
    try:
        webview.create_window(
            "Precursor Manager",
            url=str(html),
            js_api=ManagerApi(),
            width=920,
            height=600,
            min_size=(720, 460),
        )
        webview.start(http_server=True, debug=bool(os.environ.get(DEBUG_ENV_VAR)))
    except Exception as exc:
        # Linux without a GTK or Qt backend, typically.
        print(f"Could not open the Precursor Manager window: {exc}", file=sys.stderr)
        return 1
    return 0

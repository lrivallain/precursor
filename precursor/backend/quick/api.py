"""What the quick prompt page calls: ``window.pywebview.api.<method>()``.

Mirrored by ``frontend/src/quick/bridge.ts``. As in the Manager's bridge, a
failure is an exception whose message the page shows as it is, and only
public methods reach the page.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Any, Literal, TypedDict

from precursor.backend import instances, tray_instances
from precursor.backend.manager.api import State, state_of
from precursor.backend.quick import prefs, send, shortcut
from precursor.backend.quick.prefs import Mode

WIDTH = 760
_MIN_HEIGHT = 80
_MAX_HEIGHT = 640


class QuickInstance(TypedDict):
    name: str
    label: str
    is_default: bool
    color: str
    state: State


class QuickSnapshot(TypedDict):
    instances: list[QuickInstance]
    instance: str
    mode: Mode
    # The shortcut as the OS writes it ("⌥⇧Space"); "" when it is off.
    shortcut: str
    platform: Literal["darwin", "win32", "linux"]


class SentInfo(TypedDict):
    kind: Mode
    title: str
    url: str
    instance: str


# Told of every prompt sent, and whether the user asked to open it.
Report = Callable[[send.Sent, bool], None]


def _platform() -> Literal["darwin", "win32", "linux"]:
    return "darwin" if sys.platform == "darwin" else "win32" if sys.platform == "win32" else "linux"


class QuickApi:
    """The bar's calls. ``report`` hears of every prompt sent (the tray notifies and opens)."""

    def __init__(self, *, resident: bool, report: Report) -> None:
        self._resident = resident
        self._report = report
        self._window: Any = None
        self._on_hide: Callable[[], None] = lambda: None

    def _attach(self, window: Any, on_hide: Callable[[], None]) -> None:
        self._window = window
        self._on_hide = on_hide

    def snapshot(self) -> QuickSnapshot:
        rows = tray_instances.poll()
        saved = prefs.load()
        names = [row.instance.name for row in rows]
        label = ""
        if saved.enabled:
            label = shortcut.parse(saved.shortcut).label(sys.platform)
        return {
            "instances": [_describe(row) for row in rows],
            # The Manager's target first, then the last one used; a removed one:
            # back to `default`.
            "instance": next(
                (n for n in (saved.target, saved.instance) if n in names), instances.DEFAULT
            ),
            "mode": saved.mode,
            "shortcut": label,
            "platform": _platform(),
        }

    def context(self, name: str) -> send.Context:
        return send.context(name)

    def send(
        self, name: str, mode: Mode, prompt: str, topic_id: int | None, open_after: bool
    ) -> SentInfo:
        if mode not in prefs.MODES:
            raise send.SendError(f"Unknown mode {mode!r}.")
        sent = send.send(name, mode, prompt, int(topic_id) if topic_id else None)
        prefs.save(instance=sent.instance, mode=mode)
        self._report(sent, bool(open_after))
        return {"kind": sent.kind, "title": sent.title, "url": sent.url, "instance": sent.instance}

    def hide(self) -> None:
        """Out of the way: hidden until the next shortcut, or closed when run on its own."""
        if self._window is None:
            return
        if self._resident:
            self._window.hide()
            self._on_hide()
        else:
            self._window.destroy()

    def fit(self, height: float) -> None:
        """Follow the page's height (a menu opening, a longer prompt)."""
        if self._window is not None:
            self._window.resize(WIDTH, max(_MIN_HEIGHT, min(_MAX_HEIGHT, int(height))))


def _describe(row: tray_instances.Row) -> QuickInstance:
    state, _error = state_of(row)
    return {
        "name": row.instance.name,
        "label": row.instance.shown_name,
        "is_default": row.instance.name == instances.DEFAULT,
        "color": row.instance.color,
        "state": state,
    }

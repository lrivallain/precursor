"""Where the quick prompt bar shows: the screen under the mouse, near its top.

With several monitors, the one the user works on is the one the mouse is on.
pywebview's ``move`` is relative to the screen the window was created on (on
macOS), so there the frame is set through AppKit directly, in its own
bottom-left coordinates.
"""

from __future__ import annotations

import importlib
import sys
from collections.abc import Sequence
from typing import Any, Protocol

# The bar's top sits this far down the screen, as Spotlight's does.
TOP_FRACTION = 0.22


class Rect(Protocol):
    x: float
    y: float
    width: float
    height: float


def pick(screens: Sequence[Rect], point: tuple[float, float] | None) -> Rect | None:
    """The screen holding ``point``, else the first one (the main screen)."""
    if point is not None:
        px, py = point
        for screen in screens:
            if (
                screen.x <= px < screen.x + screen.width
                and screen.y <= py < screen.y + screen.height
            ):
                return screen
    return screens[0] if screens else None


def top_left(screen: Rect, width: int) -> tuple[int, int]:
    """Centred across ``screen``, a fifth of the way down (top-left origin)."""
    return int(screen.x + (screen.width - width) / 2), int(screen.y + screen.height * TOP_FRACTION)


def place(webview: Any, window: Any, width: int) -> None:
    if sys.platform == "darwin":
        _place_mac(window, width)
        return
    screens = list(getattr(webview, "screens", None) or [])
    screen = pick(screens, _cursor_windows() if sys.platform == "win32" else None)
    if screen is not None:
        window.move(*top_left(screen, width))


def _cursor_windows() -> tuple[float, float] | None:  # pragma: no cover - Windows only
    import ctypes
    from ctypes import wintypes

    point = wintypes.POINT()
    if not ctypes.WinDLL("user32").GetCursorPos(ctypes.byref(point)):  # type: ignore[attr-defined]
        return None
    return float(point.x), float(point.y)


def _place_mac(window: Any, width: int) -> None:  # pragma: no cover - needs AppKit
    appkit = importlib.import_module("AppKit")
    helper = importlib.import_module("PyObjCTools.AppHelper")
    cocoa = importlib.import_module("webview.platforms.cocoa")

    def run() -> None:
        view = cocoa.BrowserView.instances.get(window.uid)
        if view is None:
            return
        mouse = appkit.NSEvent.mouseLocation()
        frames = [s.frame() for s in appkit.NSScreen.screens()]
        # AppKit's frames share one bottom-left origin, like the mouse location.
        frame = next(
            (
                f
                for f in frames
                if f.origin.x <= mouse.x < f.origin.x + f.size.width
                and f.origin.y <= mouse.y < f.origin.y + f.size.height
            ),
            frames[0] if frames else None,
        )
        if frame is None:
            return
        x = frame.origin.x + (frame.size.width - width) / 2
        top = frame.origin.y + frame.size.height * (1 - TOP_FRACTION)
        view.window.setFrameTopLeftPoint_(appkit.NSPoint(x, top))

    helper.callAfter(run)

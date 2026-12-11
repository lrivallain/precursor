"""A system-wide shortcut, registered with the OS.

macOS and Windows have an API for exactly this, which needs no permission:
Carbon's ``RegisterEventHotKey`` (``hotkey_mac.py``) and ``RegisterHotKey``
(``hotkey_windows.py``). Keyloggers like ``pynput`` would need Accessibility
access on macOS and don't work on Wayland; elsewhere the user binds
``precursor quick`` in their desktop's keyboard settings instead.
"""

from __future__ import annotations

import importlib
import sys
from collections.abc import Callable
from typing import Protocol

from precursor.backend.quick.shortcut import Shortcut

_BACKENDS = {
    "darwin": "precursor.backend.quick.hotkey_mac",
    "win32": "precursor.backend.quick.hotkey_windows",
}

UNSUPPORTED = (
    "This system has no global shortcut Precursor can register: bind `precursor quick` "
    "to a shortcut in your desktop's keyboard settings."
)


class HotkeyError(Exception):
    """The shortcut couldn't be registered, with the reason as a sentence."""


class Registration(Protocol):
    def unregister(self) -> None: ...


def supported(platform: str = sys.platform) -> bool:
    return platform in _BACKENDS


def register(shortcut: Shortcut, callback: Callable[[], None]) -> Registration:
    """Call ``callback`` whenever ``shortcut`` is pressed, in any app.

    On macOS, call it from the main thread: the shortcut is delivered by the
    application's run loop, which the tray's icon drives. ``callback`` runs
    there too (macOS) or on a thread of its own (Windows): keep it short.
    """
    backend = _BACKENDS.get(sys.platform)
    if backend is None:
        raise HotkeyError(UNSUPPORTED)
    module = importlib.import_module(backend)
    registration: Registration = module.register(shortcut, callback)
    return registration

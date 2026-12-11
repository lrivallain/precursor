"""Windows global shortcuts through ``RegisterHotKey`` (ctypes).

A hotkey registered with no window posts ``WM_HOTKEY`` to the registering
thread's message queue, so each registration owns a thread that registers it
and pumps that queue until :meth:`unregister` posts ``WM_QUIT``.
"""

from __future__ import annotations

import ctypes
import logging
import threading
from collections.abc import Callable
from typing import Any

from precursor.backend.quick.hotkey import HotkeyError
from precursor.backend.quick.shortcut import Shortcut

logger = logging.getLogger(__name__)

_MODIFIERS = {"alt": 0x0001, "ctrl": 0x0002, "shift": 0x0004, "cmd": 0x0008}
_MOD_NOREPEAT = 0x4000
_WM_HOTKEY = 0x0312
_WM_QUIT = 0x0012
_ALREADY_REGISTERED = 1409  # ERROR_HOTKEY_ALREADY_REGISTERED
_HOTKEY_ID = 1
_REGISTER_TIMEOUT = 5.0


# Scan codes of the keys by position (set 1, as named on a US layout): the
# recorder stores positions (``KeyboardEvent.code``), as macOS key codes are.
_SCAN_CODES = {
    **dict(zip("qwertyuiop", range(0x10, 0x1A), strict=True)),
    **dict(zip("asdfghjkl", range(0x1E, 0x27), strict=True)),
    **dict(zip("zxcvbnm", range(0x2C, 0x33), strict=True)),
    **dict(zip("1234567890", range(0x02, 0x0C), strict=True)),
}
_MAPVK_VSC_TO_VK = 1


def virtual_key(key: str, layout_vk: Callable[[int], int] | None = None) -> int:
    """The ``VK_*`` code of a key :mod:`shortcut` accepts.

    Letters and digits name a position: ``layout_vk`` turns its scan code into
    the virtual key the keyboard layout puts there (on a German layout, the
    key where a US one has Y is VK_Z), so the shortcut fires on the key that
    was recorded.
    """
    if key == "space":
        return 0x20
    if key.startswith("f") and key[1:].isdigit():
        return 0x6F + int(key[1:])  # VK_F1 is 0x70
    scan = _SCAN_CODES.get(key)
    mapped = layout_vk(scan) if layout_vk and scan is not None else 0
    return mapped or ord(key.upper())


class _Registration:
    def __init__(self, shortcut: Shortcut, callback: Callable[[], None]) -> None:
        self._shortcut = shortcut
        self._callback = callback
        self._ready = threading.Event()
        self._error: str | None = None
        self._thread_id = 0
        # Set when start() gave up waiting: a late registration then undoes itself.
        self._abandoned = threading.Event()
        self._thread = threading.Thread(target=self._run, name="quick-hotkey", daemon=True)

    def start(self) -> None:
        self._thread.start()
        if not self._ready.wait(_REGISTER_TIMEOUT):
            self._abandoned.set()
            raise HotkeyError("Windows did not answer when registering the shortcut.")
        if self._error:
            raise HotkeyError(self._error)

    def _vk(self, user32: Any) -> int:  # pragma: no cover - needs Windows
        # This thread's layout, read once: a later layout change takes effect
        # when the shortcut is registered again.
        return virtual_key(
            self._shortcut.key, lambda scan: user32.MapVirtualKeyW(scan, _MAPVK_VSC_TO_VK)
        )

    def _run(self) -> None:  # pragma: no cover - needs a Windows message loop
        from ctypes import wintypes

        user32: Any = ctypes.WinDLL("user32", use_last_error=True)  # type: ignore[attr-defined]
        kernel32: Any = ctypes.WinDLL("kernel32")  # type: ignore[attr-defined]
        self._thread_id = kernel32.GetCurrentThreadId()
        modifiers = sum(_MODIFIERS[m] for m in self._shortcut.modifiers) | _MOD_NOREPEAT
        if not user32.RegisterHotKey(None, _HOTKEY_ID, modifiers, self._vk(user32)):
            code = ctypes.get_last_error()  # type: ignore[attr-defined]
            self._error = (
                "Another app already uses this shortcut: pick another one."
                if code == _ALREADY_REGISTERED
                else f"Windows refused the shortcut (error {code})."
            )
            self._ready.set()
            return
        self._ready.set()
        if self._abandoned.is_set():
            user32.UnregisterHotKey(None, _HOTKEY_ID)
            return
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == _WM_HOTKEY:
                    try:
                        self._callback()
                    except Exception:
                        logger.exception("The quick prompt shortcut's action failed")
        finally:
            user32.UnregisterHotKey(None, _HOTKEY_ID)

    def unregister(self) -> None:  # pragma: no cover - needs a Windows message loop
        if self._thread_id and self._thread.is_alive():
            user32 = ctypes.WinDLL("user32")  # type: ignore[attr-defined]
            user32.PostThreadMessageW(self._thread_id, _WM_QUIT, 0, 0)
            self._thread.join(timeout=_REGISTER_TIMEOUT)


def register(shortcut: Shortcut, callback: Callable[[], None]) -> _Registration:
    registration = _Registration(shortcut, callback)
    registration.start()
    return registration

"""macOS global shortcuts through Carbon's ``RegisterEventHotKey`` (ctypes).

Still the supported way to get a system-wide hotkey on macOS, and unlike an
event tap it needs no Accessibility permission. The handler is installed on the
application's event target, which the Cocoa run loop the tray's icon drives
dispatches to: register from the main thread.
"""

from __future__ import annotations

import ctypes
import logging
from collections.abc import Callable
from typing import Any

from precursor.backend.quick.hotkey import HotkeyError
from precursor.backend.quick.shortcut import Shortcut

logger = logging.getLogger(__name__)

_CARBON = "/System/Library/Frameworks/Carbon.framework/Carbon"

# Virtual key codes (Events.h, kVK_*): physical keys of the ANSI layout.
_KEYCODES = {
    **dict(
        zip("asdfhgzxcv", (0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x09), strict=True)
    ),
    **dict(zip("bqwerty", (0x0B, 0x0C, 0x0D, 0x0E, 0x0F, 0x10, 0x11), strict=True)),
    **dict(zip("123465", (0x12, 0x13, 0x14, 0x15, 0x16, 0x17), strict=True)),
    **dict(zip("978", (0x19, 0x1A, 0x1C), strict=True)),
    **dict(
        zip("0ouipljkmn", (0x1D, 0x1F, 0x20, 0x22, 0x23, 0x25, 0x26, 0x28, 0x2E, 0x2D), strict=True)
    ),
    "space": 0x31,
    **{
        f"f{n}": code
        for n, code in enumerate(
            (0x7A, 0x78, 0x63, 0x76, 0x60, 0x61, 0x62, 0x64, 0x65, 0x6D, 0x67, 0x6F), start=1
        )
    },
}
_MODIFIERS = {"cmd": 1 << 8, "shift": 1 << 9, "alt": 1 << 11, "ctrl": 1 << 12}

_EVENT_CLASS_KEYBOARD = int.from_bytes(b"keyb", "big")
_EVENT_HOTKEY_PRESSED = 5
_SIGNATURE = int.from_bytes(b"PRQK", "big")
_HOTKEY_EXISTS = -9878  # eventHotKeyExistsErr

_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int32, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p)


class _HotKeyID(ctypes.Structure):
    _fields_ = [("signature", ctypes.c_uint32), ("id", ctypes.c_uint32)]


class _EventTypeSpec(ctypes.Structure):
    _fields_ = [("eventClass", ctypes.c_uint32), ("eventKind", ctypes.c_uint32)]


def _carbon() -> Any:
    lib = ctypes.CDLL(_CARBON)
    lib.GetApplicationEventTarget.restype = ctypes.c_void_p
    lib.InstallEventHandler.argtypes = [
        ctypes.c_void_p,
        _HANDLER,
        ctypes.c_ulong,
        ctypes.POINTER(_EventTypeSpec),
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    lib.InstallEventHandler.restype = ctypes.c_int32
    lib.RegisterEventHotKey.argtypes = [
        ctypes.c_uint32,
        ctypes.c_uint32,
        _HotKeyID,
        ctypes.c_void_p,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    lib.RegisterEventHotKey.restype = ctypes.c_int32
    lib.UnregisterEventHotKey.argtypes = [ctypes.c_void_p]
    lib.RemoveEventHandler.argtypes = [ctypes.c_void_p]
    return lib


class _Registration:
    def __init__(self, carbon: Any, callback: Callable[[], None]) -> None:
        self._carbon = carbon
        # Kept here: ctypes would free a callback nobody references, and Carbon
        # would then call into freed memory.
        self._handler = _HANDLER(self._on_event)
        self._callback = callback
        self.handler_ref = ctypes.c_void_p()
        self.hotkey_ref = ctypes.c_void_p()

    def _on_event(self, _call: Any, _event: Any, _data: Any) -> int:
        try:
            self._callback()
        except Exception:  # pragma: no cover - never let an error unwind into Carbon
            logger.exception("The quick prompt shortcut's action failed")
        return 0

    def install(self, shortcut: Shortcut) -> None:
        target = self._carbon.GetApplicationEventTarget()
        spec = _EventTypeSpec(_EVENT_CLASS_KEYBOARD, _EVENT_HOTKEY_PRESSED)
        status = self._carbon.InstallEventHandler(
            target, self._handler, 1, ctypes.byref(spec), None, ctypes.byref(self.handler_ref)
        )
        if status != 0:
            raise HotkeyError(f"macOS refused the shortcut's handler (error {status}).")
        modifiers = sum(_MODIFIERS[m] for m in shortcut.modifiers)
        status = self._carbon.RegisterEventHotKey(
            _KEYCODES[shortcut.key],
            modifiers,
            _HotKeyID(_SIGNATURE, 1),
            target,
            0,
            ctypes.byref(self.hotkey_ref),
        )
        if status != 0:
            self.unregister()
            if status == _HOTKEY_EXISTS:
                raise HotkeyError("Another app already uses this shortcut: pick another one.")
            raise HotkeyError(f"macOS refused the shortcut (error {status}).")

    def unregister(self) -> None:
        if self.hotkey_ref:
            self._carbon.UnregisterEventHotKey(self.hotkey_ref)
            self.hotkey_ref = ctypes.c_void_p()
        if self.handler_ref:
            self._carbon.RemoveEventHandler(self.handler_ref)
            self.handler_ref = ctypes.c_void_p()


def register(shortcut: Shortcut, callback: Callable[[], None]) -> _Registration:
    try:
        carbon = _carbon()
    except OSError as exc:
        raise HotkeyError(f"Carbon is not available: {exc}") from exc
    registration = _Registration(carbon, callback)
    registration.install(shortcut)
    return registration

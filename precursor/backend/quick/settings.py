"""The quick prompt as Precursor Manager shows and changes it.

The Manager saves the shortcut; the tray, another process, registers it on its
next poll and records how that went. This puts the two together: whether the
shortcut is live, waiting for the tray, or refused and why.
"""

from __future__ import annotations

import sys
from typing import Literal, TypedDict

from precursor.backend.quick import hotkey, prefs, shortcut

# active: registered by the tray. pending: saved, not yet picked up by the tray.
# no_tray: no tray to register it. failed: the tray couldn't (see `error`).
# unsupported: no global shortcuts on this system. off: disabled.
ShortcutState = Literal["active", "pending", "no_tray", "failed", "unsupported", "off"]


class QuickPromptInfo(TypedDict):
    enabled: bool
    shortcut: str
    # As the OS writes it: "⌥⇧Space" on macOS, "Alt+Shift+Space" elsewhere.
    label: str
    state: ShortcutState
    error: str | None


def describe() -> QuickPromptInfo:
    saved = prefs.load()
    state, error = _state(saved)
    return {
        "enabled": saved.enabled,
        "shortcut": saved.shortcut,
        "label": shortcut.parse(saved.shortcut).label(sys.platform),
        "state": state,
        "error": error,
    }


def update(enabled: bool, spec: str) -> QuickPromptInfo:
    """Save the shortcut (refusing one that can't be used) and whether it is on."""
    prefs.save(enabled=bool(enabled), shortcut=shortcut.normalize(spec))
    return describe()


def _state(saved: prefs.Prefs) -> tuple[ShortcutState, str | None]:
    if not saved.enabled:
        return "off", None
    if not hotkey.supported():
        return "unsupported", hotkey.UNSUPPORTED
    from precursor.backend import tray

    if tray.running_pid() is None:
        return "no_tray", None
    status = prefs.load_status()
    if status.shortcut != saved.shortcut:
        return "pending", None
    return ("failed", status.error) if status.error else ("active", None)

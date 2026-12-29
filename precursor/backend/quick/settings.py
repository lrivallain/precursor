"""The quick prompt as Precursor Manager shows and changes it.

The Manager saves the shortcut; the tray, another process, registers it on its
next poll and records how that went. This puts the two together: whether the
shortcut is live, waiting for the tray, or refused and why.
"""

from __future__ import annotations

import sys
from typing import Literal, TypedDict

from precursor.backend import instances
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
    # The instance the bar opens on ("" = the last one used), and the choices.
    target: str
    targets: list[str]


def describe() -> QuickPromptInfo:
    saved = prefs.load()
    state, error = _state(saved)
    names = [i.name for i in instances.all_instances()]
    return {
        "enabled": saved.enabled,
        "shortcut": saved.shortcut,
        "label": shortcut.parse(saved.shortcut).label(sys.platform),
        "state": state,
        "error": error,
        "target": saved.target if saved.target in names else "",
        "targets": names,
    }


def update(enabled: bool, spec: str, target: str = "") -> QuickPromptInfo:
    """Save the shortcut (refusing one that can't be used), whether it is on, and the target."""
    if target and instances.find(target) is None:
        raise instances.InstanceError(f"Unknown instance {target!r}.")
    prefs.save(enabled=bool(enabled), shortcut=shortcut.normalize(spec), target=target)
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

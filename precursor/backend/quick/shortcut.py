"""Global shortcuts as text: ``"alt+shift+space"``, parsed and shown.

The same spelling on every platform; ``cmd`` is ⌘ on macOS and the Windows
key on Windows. Kept to keys every keyboard layout has in the same place
(letters, digits, Space, F1-F12), so the shortcut means the same thing on
the hotkey APIs, which take physical keys.
"""

from __future__ import annotations

import string
from dataclasses import dataclass

# In the order they are written and shown.
MODIFIERS = ("ctrl", "alt", "shift", "cmd")
_ALIASES = {
    "control": "ctrl",
    "option": "alt",
    "opt": "alt",
    "command": "cmd",
    "meta": "cmd",
    "super": "cmd",
    "win": "cmd",
}
KEYS = (
    tuple(string.ascii_lowercase)
    + tuple(string.digits)
    + ("space",)
    + tuple(f"f{n}" for n in range(1, 13))
)
DEFAULT = "alt+shift+space"

_MAC_SYMBOLS = {"ctrl": "⌃", "alt": "⌥", "shift": "⇧", "cmd": "⌘"}
_PC_NAMES = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "cmd": "Win"}


class ShortcutError(ValueError):
    """A shortcut that can't be used, with the reason as a sentence."""


@dataclass(frozen=True)
class Shortcut:
    modifiers: frozenset[str]
    key: str

    def spec(self) -> str:
        """The canonical spelling: modifiers in a fixed order, then the key."""
        return "+".join([m for m in MODIFIERS if m in self.modifiers] + [self.key])

    def label(self, platform: str) -> str:
        """How the OS writes it: ``⌥⇧Space`` on macOS, ``Alt+Shift+Space`` elsewhere."""
        key = self.key.capitalize() if len(self.key) > 1 else self.key.upper()
        ordered = [m for m in MODIFIERS if m in self.modifiers]
        if platform == "darwin":
            # macOS orders them ⌃⌥⇧⌘, as MODIFIERS does.
            return "".join(_MAC_SYMBOLS[m] for m in ordered) + key
        return "+".join([_PC_NAMES[m] for m in ordered] + [key])


def parse(spec: str) -> Shortcut:
    """``spec`` as a :class:`Shortcut`, or :class:`ShortcutError` saying why not."""
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if not parts:
        raise ShortcutError("Press a key combination for the shortcut.")
    *mods, key = parts
    names = frozenset(_ALIASES.get(m, m) for m in mods)
    unknown = sorted(names - set(MODIFIERS))
    if unknown:
        raise ShortcutError(f"Unknown modifier {unknown[0]!r}.")
    if key not in KEYS:
        raise ShortcutError("Use a letter, a digit, Space or F1-F12 as the key.")
    # Shift alone would take a capital letter away from every other app.
    if not names - {"shift"}:
        raise ShortcutError("Hold Ctrl, Alt or ⌘/Win with the key.")
    return Shortcut(names, key)


def normalize(spec: str) -> str:
    return parse(spec).spec()

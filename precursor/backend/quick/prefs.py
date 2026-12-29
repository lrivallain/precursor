"""The quick prompt's settings, and what the tray made of its shortcut.

Three processes share them: Precursor Manager sets the shortcut, the tray
registers it, and the quick prompt window remembers the last instance and mode.
None of them opens a database, and one install serves every instance, so they
are JSON files beside the instance registry, like ``update_prefs``.
"""

from __future__ import annotations

import contextlib
import json
import os
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path
from typing import Any, Literal

from precursor.backend import file_lock, instances
from precursor.backend.quick import shortcut

Mode = Literal["chat", "agent"]
MODES: tuple[Mode, ...] = ("chat", "agent")

_PREFS = "quick-prompt.json"
_STATUS = "quick-prompt.status.json"


@dataclass(frozen=True)
class Prefs:
    # Whether the tray registers the global shortcut.
    enabled: bool = True
    shortcut: str = shortcut.DEFAULT
    # The bar opens on these: the last ones a prompt was sent with.
    instance: str = instances.DEFAULT
    mode: Mode = "chat"
    # The instance the bar always opens on, chosen in the Manager ("" = the
    # last one used). On a laptop, usually its satellite (ADR-0003).
    target: str = ""


@dataclass(frozen=True)
class Status:
    """The tray's last registration: which shortcut, and why it failed."""

    shortcut: str = ""
    error: str | None = None


def _path(name: str) -> Path:
    return instances.root() / name


def _read(name: str) -> dict[str, Any]:
    try:
        raw = json.loads(_path(name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _write(name: str, data: dict[str, Any]) -> None:
    """Through a temporary file and a rename: a reader never sees half of it."""
    path = _path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        tmp.write_text(json.dumps(data), encoding="utf-8")
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(OSError):
            tmp.unlink()


def _valid(key: str, value: Any) -> bool:
    if key == "enabled":
        return isinstance(value, bool)
    if key == "mode":
        return value in MODES
    if key == "target":
        return isinstance(value, str)
    if key == "shortcut":
        try:
            shortcut.parse(value if isinstance(value, str) else "")
        except shortcut.ShortcutError:
            return False
        return True
    return isinstance(value, str) and bool(value)


def load() -> Prefs:
    """The saved settings; anything missing or invalid keeps its default."""
    raw = _read(_PREFS)
    known = {f.name for f in fields(Prefs)}
    return Prefs(**{k: v for k, v in raw.items() if k in known and _valid(k, v)})


def save(**changes: Any) -> Prefs:
    """Merge ``changes`` (already checked by the caller) into the saved settings."""
    path = _path(_PREFS)
    path.parent.mkdir(parents=True, exist_ok=True)
    with file_lock.held(path.with_suffix(".lock")):
        prefs = replace(load(), **changes)
        _write(_PREFS, asdict(prefs))
    return prefs


def load_status() -> Status:
    raw = _read(_STATUS)
    error = raw.get("error")
    return Status(str(raw.get("shortcut") or ""), error if isinstance(error, str) else None)


def save_status(status: Status) -> None:
    _write(_STATUS, asdict(status))


def clear_status() -> None:
    with contextlib.suppress(OSError):
        _path(_STATUS).unlink()

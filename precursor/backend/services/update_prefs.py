"""The user's update preferences: channel, background checks, notifications.

Set from Precursor Manager and read by the tray, separate processes that run
whether or not an instance is up and never open a database. So they live in a
small JSON file rather than in the ``AppSetting`` table. One install serves
every named instance (``instances.py``) and an update replaces it for all of
them, so the file sits beside the instance registry, not in one instance's data
directory.

The ``PRECURSOR_UPDATE_CHANNEL`` and ``PRECURSOR_UPDATE_NOTIFY`` environment
variables are the factory defaults until the user saves a choice here. They are
read as the ``default`` instance sees them, whichever process asks: a named
instance's ``.env`` must not give it a channel of its own.
"""

from __future__ import annotations

import contextlib
import json
import os
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Literal

from precursor.backend import file_lock
from precursor.backend.config import Settings

Channel = Literal["stable", "nightly"]
CHANNELS: tuple[Channel, ...] = ("stable", "nightly")

_FILENAME = "update-prefs.json"


@dataclass(frozen=True)
class UpdatePrefs:
    # ``None`` follows the running build: a dev version tracks nightly, a
    # tagged one tracks stable. Only reachable through an empty
    # ``PRECURSOR_UPDATE_CHANNEL``.
    channel: Channel | None = "stable"
    # Background checks (the tray's half-hourly poll). A manual "Check for
    # updates" and ``precursor service update`` still work when this is off.
    checks_enabled: bool = True
    # Whether a background check that finds a new build posts an OS
    # notification. Off by default: the tray menu says so either way, and a
    # notification mid-meeting is the interruption this setting exists to avoid.
    notifications_enabled: bool = False


def _path() -> Path:
    from precursor.backend import instances

    return instances.root() / _FILENAME


def _legacy_path() -> Path:
    """Where releases before named instances kept the file: the data directory
    (of ``default``, the only instance there was)."""
    from precursor.backend import instances

    return Path(instances.default_instance().data_dir) / _FILENAME


def _as_channel(raw: Any) -> Channel | None:
    value = raw.strip().lower() if isinstance(raw, str) else ""
    return value if value in CHANNELS else None


def _install_value(field: str) -> str:
    """``PRECURSOR_<FIELD>`` as the ``default`` instance sees it: this process's
    environment, else ``default``'s ``.env``, else the factory default.

    Read directly rather than through ``default``'s ``Settings``: building those
    from a named instance's process briefly lifts its variables from
    ``os.environ`` (``instances._default_environ``), which a child process
    spawned meanwhile would inherit. Only the instance's location is exported
    there, never these, so the environment is the install's.
    """
    from precursor.backend import instances

    key = f"PRECURSOR_{field.upper()}"
    # Case-insensitive, like `Settings`.
    value = next((v for k, v in os.environ.items() if k.upper() == key), None)
    if value is None:
        env_file = instances.env_file_of(instances.default_instance())
        value = instances.env_file_value(env_file, key, keep_empty=True)
    if value is None:
        value = Settings.model_fields[field].default
    return str(value)


def _env_defaults() -> UpdatePrefs:
    return UpdatePrefs(
        channel=_as_channel(_install_value("update_channel")),
        notifications_enabled=_install_value("update_notify").strip().lower() not in ("", "off"),
    )


def _saved() -> dict[str, Any]:
    """The choices saved in the file, each one valid; absent ones are not chosen."""
    path = _path()
    # Until the first save writes the shared file, the old one still holds the
    # user's choice.
    if not path.is_file():
        path = _legacy_path()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(raw, dict):
        return {}
    saved: dict[str, Any] = {}
    # A saved null means "follow the running build"; anything unknown is ignored.
    if (raw.get("channel") is None and "channel" in raw) or _as_channel(raw.get("channel")):
        saved["channel"] = _as_channel(raw["channel"])
    for key in ("checks_enabled", "notifications_enabled"):
        if isinstance(raw.get(key), bool):
            saved[key] = raw[key]
    return saved


def load() -> UpdatePrefs:
    """The saved preferences over the environment defaults."""
    return replace(_env_defaults(), **_saved())


def save(**changes: Any) -> UpdatePrefs:
    """Merge ``changes`` into the saved choices and write them.

    Only what was chosen is written, so the environment defaults still apply
    to the rest. Written to a temporary file and renamed, so the tray never
    reads half a file. Locked from load to rename: Precursor Manager windows
    may save at once.
    """
    replace(UpdatePrefs(), **changes)  # TypeError on a field that doesn't exist
    if changes.get("channel") is not None and _as_channel(changes["channel"]) is None:
        raise ValueError(f"Unknown update channel {changes['channel']!r}")
    path = _path()
    with file_lock.held(path.with_suffix(".lock")):
        saved = {**_saved(), **changes}
        # Computed here, not re-read after the lock: on Windows a read while
        # another save renames over the file makes that rename fail.
        prefs = replace(_env_defaults(), **saved)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(saved), encoding="utf-8")
        try:
            os.replace(tmp, path)
        finally:
            with contextlib.suppress(OSError):
                tmp.unlink()
    return prefs

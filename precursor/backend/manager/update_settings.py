"""The update preferences as Precursor Manager shows and changes them.

One install serves every instance, and an update replaces it for all of them,
so the channel and the background checks are set once, here, rather than in
each instance's Settings. They are saved beside the instance registry
(``services/update_prefs.py``), where the tray and every instance read them.
"""

from __future__ import annotations

from typing import TypedDict

from precursor.backend.services import update_prefs, updates
from precursor.backend.services.update_prefs import Channel


class UpdateSettingsInfo(TypedDict):
    # The channel in effect: the saved one, else the one the running build follows.
    channel: Channel
    checks_enabled: bool
    notifications_enabled: bool


def describe() -> UpdateSettingsInfo:
    prefs = update_prefs.load()
    return {
        "channel": updates.default_channel(),
        "checks_enabled": prefs.checks_enabled,
        "notifications_enabled": prefs.notifications_enabled,
    }


def update(channel: str, checks_enabled: bool, notifications_enabled: bool) -> UpdateSettingsInfo:
    """Save what differs from what is in effect, so the environment defaults
    keep applying to the rest. Above all the channel: pinning the one a build
    follows would keep a later nightly install on releases."""
    if channel not in update_prefs.CHANNELS:
        raise ValueError(f"Unknown update channel {channel!r}: choose stable or nightly.")
    current: dict[str, object] = dict(describe())
    wanted: dict[str, object] = {
        "channel": channel,
        "checks_enabled": bool(checks_enabled),
        "notifications_enabled": bool(notifications_enabled),
    }
    changes = {k: v for k, v in wanted.items() if current[k] != v}
    if changes:
        update_prefs.save(**changes)
    return describe()

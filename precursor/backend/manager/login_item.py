"""An instance's login item, as the manager's "Start at login" switch drives it.

The same steps as ``service install`` / ``service uninstall`` for one instance
(never the tray's item: the manager is opened from the tray), with one rule
added: the switch never changes whether the instance runs *now*. launchd and
systemd start a unit as they register it and stop it as they drop it, so the
instance is put back the way it was.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Iterator

from precursor.backend import autostart, instances, supervisor
from precursor.backend.instances import Instance

# How long a dropped login item's process gets to exit before it is started
# again outside the service manager (it holds the data directory until then).
_SETTLE_SECONDS = 15.0
_SETTLE_POLL_SECONDS = 0.2


def installed(name: str) -> bool:
    try:
        return autostart.info(autostart.app_unit(name)).installed
    except (autostart.AutostartError, OSError):
        return False


def set_enabled(instance: Instance, enabled: bool) -> None:
    cfg = instance.settings()
    running = supervisor.status(cfg).running
    unit = autostart.app_unit(instance.name)
    if enabled:
        # Before the unit exists, so it starts on a port it can bind (see
        # `service install`); a busy unpinned port moves, and `.env` says so.
        supervisor.reserve_port(cfg=cfg)
        autostart.install(unit)
        if not running:
            supervisor.stop(cfg=instance.settings())
        return
    autostart.uninstall(unit)
    if running:
        _start_when_released(instance)


def reinstall_stopped(name: str) -> None:
    """Register ``name``'s login item again, leaving the instance stopped."""
    instance = instances.find(name)
    if instance is None:
        raise instances.InstanceError(f"Unknown instance {name!r}.")
    autostart.install(autostart.app_unit(name))
    supervisor.stop(cfg=instance.settings())


@contextlib.contextmanager
def lifted(name: str) -> Iterator[bool]:
    """Drop ``name``'s login item for the block, which renames or removes it.

    Yields whether it had one. ``instances.rename`` and ``remove`` refuse an
    instance with a login item (it would name an instance that no longer
    exists); when the block fails, the item is put back.
    """
    had = installed(name)
    if had:
        autostart.uninstall(autostart.app_unit(name))
    try:
        yield had
    except BaseException as exc:
        # Not when the block got as far as deregistering it (a removal whose
        # data could not all be deleted): there is nothing left to start.
        if not had or instances.find(name) is None:
            raise
        try:
            reinstall_stopped(name)
        except Exception as again:
            if isinstance(exc, Exception):
                raise instances.InstanceError(
                    f"{exc}; and its login item could not be restored: {again}"
                ) from exc
            exc.add_note(f"Its login item could not be restored: {again}")
        raise


def _start_when_released(instance: Instance) -> None:
    cfg = instance.settings()
    deadline = time.monotonic() + _SETTLE_SECONDS
    while time.monotonic() < deadline and (
        supervisor.status(cfg).running or instances.data_dir_in_use(cfg.data_dir)
    ):
        time.sleep(_SETTLE_POLL_SECONDS)
    supervisor.start(cfg=cfg)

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

from precursor.backend import autostart, default_label, instances, supervisor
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
    # Read first: once dropped, nothing says whether launchd/systemd ran it. A
    # Windows Run entry never owned the process, so dropping it stops nothing.
    owned = autostart.info(unit).controllable
    autostart.uninstall(unit)
    if running and owned:
        _start_when_released(instance)


def refuse_running(instance: Instance) -> None:
    """Before its login item is touched: dropping it would stop a running one."""
    state, _ = instances.state_of(instance)
    if state != "stopped":
        raise instances.InstanceError(f"{instance.name} is running: stop it first.")


def rename_with_login_item(old: str, new: str) -> Instance:
    """``instances.rename``, its login item (if any) moving to the new name.

    The item is lifted for the rename (``instances.rename`` refuses one) and
    registered again under ``new``, the instance left stopped; a failed rename
    puts it back under ``old``. ``precursor instance rename`` and the manager
    both go through here. ``default`` keeps its name: it gets a label to show.
    """
    if old == instances.DEFAULT:
        return default_label.set_label(new)  # only the name shown changes
    instance = instances.find(old)
    if instance is None:
        raise instances.InstanceError(f"Unknown instance {old!r}.")
    refuse_running(instance)
    with lifted(old) as had:
        renamed = instances.rename(old, new)
    if had:
        try:
            reinstall_stopped(renamed.name)
        except Exception as exc:
            raise instances.InstanceError(
                f"Renamed to {renamed.name!r}, but its login item could not be "
                f"registered again: {exc}. Switch “Start at login” on (or run "
                f"`precursor --instance {renamed.name} service install`) to retry."
            ) from exc
    return renamed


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
    """Start ``instance`` once its dropped unit's process let go of it.

    Checked right before starting: it may have been started again meanwhile
    (from a terminal, say), and then there is nothing to do.
    """
    cfg = instance.settings()
    deadline = time.monotonic() + _SETTLE_SECONDS
    while True:
        if not (supervisor.status(cfg).running or instances.data_dir_in_use(cfg.data_dir)):
            supervisor.start(cfg=cfg)
            return
        if time.monotonic() >= deadline:
            # Still held: it runs (again), which is what the switch promised.
            return
        time.sleep(_SETTLE_POLL_SECONDS)

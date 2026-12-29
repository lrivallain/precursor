"""Every registered instance at once: ``service … --all`` and updates.

One install serves every instance (``instances.py``), so an update has to stop
the ones that run, upgrade once, and bring back exactly those. The CLI uses
this module today; the tray drives the same helpers.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import IO

from precursor.backend import autostart, file_lock, instances, supervisor
from precursor.backend.config import Settings
from precursor.backend.instances import Instance

# What one instance's start/stop may raise without stopping the others: a login
# item (launchd/systemd) can refuse as well as the supervisor, and an instance's
# `.env` can be invalid.
_LIFECYCLE_ERRORS = (
    supervisor.SupervisorError,
    autostart.AutostartError,
    instances.InstanceError,
    OSError,
)


@dataclass(frozen=True)
class Outcome:
    """What one action did to one instance."""

    instance: Instance
    status: supervisor.Status | None = None
    error: str | None = None
    # For `stop`: whether it was running.
    stopped: bool = False


def each(
    action: Callable[[Settings], supervisor.Status],
    items: Iterable[Instance] | None = None,
) -> list[Outcome]:
    """Run ``action`` on every instance, one failure not stopping the rest."""
    outcomes: list[Outcome] = []
    for instance in instances.all_instances() if items is None else items:
        try:
            outcomes.append(Outcome(instance, status=action(instance.settings())))
        except _LIFECYCLE_ERRORS as exc:
            outcomes.append(Outcome(instance, error=str(exc)))
    return outcomes


def status_of(instance: Instance) -> supervisor.Status:
    """Its status, or "not running" when its `.env` can't be read and nothing
    holds its data directory: it can't have started with those settings."""
    try:
        return supervisor.status(instance.settings())
    except instances.InstanceError as exc:
        if instances.data_dir_in_use(instance.data_dir):
            raise supervisor.SupervisorError(f"{exc}; it is running: stop it first.") from exc
        return supervisor.Status(False, None)


def running() -> list[Instance]:
    return [i for i in instances.all_instances() if status_of(i).running]


def start(items: Iterable[Instance] | None = None) -> list[Outcome]:
    # Satellites have no app: "start everything" leaves them out (ADR-0003).
    chosen = instances.all_instances() if items is None else items
    apps = [i for i in chosen if i.role != instances.SATELLITE]
    return each(lambda cfg: supervisor.start(cfg=cfg), apps)


def stop(items: Iterable[Instance] | None = None) -> list[Outcome]:
    outcomes: list[Outcome] = []
    for instance in instances.all_instances() if items is None else items:
        try:
            outcomes.append(
                Outcome(instance, stopped=supervisor.stop(cfg=instance.stop_settings()))
            )
        except _LIFECYCLE_ERRORS as exc:
            outcomes.append(Outcome(instance, error=str(exc)))
    return outcomes


def refuse_unmanaged() -> None:
    """Refuse an update while an instance runs that nothing here can stop.

    ``precursor --instance <name>`` in a terminal records no runtime state, so
    it can't be stopped and restarted; replacing the install under it would
    leave it on stale code (and on Windows, holding the files). It holds its
    data directory's claim. Not its port: another program may well use it.
    """
    unmanaged = [
        i.name
        for i in instances.all_instances()
        if instances.data_dir_in_use(i.data_dir) and not status_of(i).running
    ]
    if unmanaged:
        names = ", ".join(unmanaged)
        raise supervisor.SupervisorError(
            f"Not updating: {names} runs outside the service (started in a terminal?). "
            "Stop it there first, then update."
        )


def failures(outcomes: list[Outcome]) -> str:
    """``"work: <error>; …"`` for the outcomes that failed, empty when none did."""
    return "; ".join(f"{o.instance.name}: {o.error}" for o in outcomes if o.error)


def raise_failures(outcomes: list[Outcome]) -> None:
    """Raise :func:`failures` as one :class:`~supervisor.SupervisorError`, if any."""
    if failed := failures(outcomes):
        raise supervisor.SupervisorError(failed)


def while_stopped[T](apply: Callable[[], T]) -> tuple[T, list[Outcome]]:
    """Stop the running instances, call ``apply``, then start exactly those again.

    They are started again even when ``apply`` fails, on whatever code is then
    installed, so a failed update never leaves them down. Refuses first while
    an instance runs that can't be stopped (:func:`refuse_unmanaged`), or
    another update does (:func:`one_update`).
    """
    with one_update():
        refuse_unmanaged()
        stopped = stop_running()
        try:
            result = apply()
        except BaseException as exc:
            # Ctrl-C included: the previous build is likely intact, bring them back.
            recovery = failures(start_as_before(stopped))
            if recovery and isinstance(exc, Exception):
                # The update's own error comes first; which instances stayed down too.
                raise supervisor.SupervisorError(
                    f"{exc}; and could not start again {recovery}"
                ) from exc
            if recovery:
                exc.add_note(f"Could not start again {recovery}")
            raise
        return result, start_as_before(stopped)


def update_lock_path() -> Path:
    return instances.root() / "update.lock"


_ANOTHER_UPDATE = "Another update is already running."


def update_running() -> bool:
    """Whether an update holds the lock now, as the Windows helper does through
    the install and the restarts.

    A probe: when free, the lock is taken and given back at once, so a second
    update starting in that instant is refused as if one were running.
    """
    path = update_lock_path()
    if not path.exists():
        return False
    with file_lock.held(path, blocking=False) as free:
        return not free


_held_until_exit: list[IO[bytes]] = []


@contextlib.contextmanager
def one_update() -> Iterator[None]:
    """Refuse a second update (the tray's and a terminal's) while one runs.

    Otherwise one restarts the instances while the other still replaces the
    install under them.
    """
    with file_lock.held(update_lock_path(), blocking=False) as held:
        if not held:
            raise supervisor.SupervisorError(_ANOTHER_UPDATE)
        yield


def hold_update_until_exit() -> Callable[[], None]:
    """Take the update lock and keep it until this process exits.

    For the Windows update, finished by a helper once this process is gone:
    the helper takes the lock as the OS drops ours, and holds it through the
    install and the restarts. Returns the release, for a failure before the
    helper is started (the tray lives on after it).
    """
    path = update_lock_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+b")
    if not file_lock.lock(handle, blocking=False):
        handle.close()
        raise supervisor.SupervisorError(_ANOTHER_UPDATE)
    # Referenced from the module: a collected handle would close, and unlock.
    _held_until_exit.append(handle)

    def release() -> None:
        _held_until_exit.remove(handle)
        handle.close()

    return release


def stop_running() -> list[tuple[Instance, supervisor.RuntimeState]]:
    """Stop the running instances; return each with where it ran.

    Stopping clears ``runtime.json``, and an instance started with
    ``--host``/``--port`` must come back there, not on its configured port.
    """
    states = []
    for instance in instances.all_instances():
        current = status_of(instance)
        if current.running and current.state is not None:
            states.append((instance, current.state))
    outcomes = stop([i for i, _ in states])
    stopped = {o.instance.name for o in outcomes if o.stopped}
    done = [(i, state) for i, state in states if i.name in stopped]
    if failed := failures(outcomes):
        # Never upgrade under a running instance: bring back what was stopped.
        recovery = failures(start_as_before(done))
        detail = f"; and could not start again {recovery}" if recovery else ""
        raise supervisor.SupervisorError(f"Not updating: could not stop {failed}{detail}")
    return done


def start_as_before(stopped: list[tuple[Instance, supervisor.RuntimeState]]) -> list[Outcome]:
    """Start each instance on the host and port it had (:func:`stop_running`)."""
    where = {i.name: state for i, state in stopped}

    def _start(cfg: Settings) -> supervisor.Status:
        if supervisor.managed_unit(cfg) is not None:
            # Its login item has its own configuration: start it as it is.
            return supervisor.start(cfg=cfg)
        state = where[cfg.instance]
        return supervisor.start(host=state.host, port=state.port, cfg=cfg)

    return each(_start, [i for i, _ in stopped])

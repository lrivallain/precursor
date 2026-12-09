"""Every registered instance at once: ``service … --all`` and updates.

One install serves every instance (``instances.py``), so an update has to stop
the ones that run, upgrade once, and bring back exactly those. The CLI uses
this module today; the tray drives the same helpers.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass

from precursor.backend import instances, supervisor
from precursor.backend.config import Settings
from precursor.backend.instances import Instance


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
        except supervisor.SupervisorError as exc:
            outcomes.append(Outcome(instance, error=str(exc)))
    return outcomes


def running() -> list[Instance]:
    return [i for i in instances.all_instances() if supervisor.status(i.settings()).running]


def start(items: Iterable[Instance] | None = None) -> list[Outcome]:
    return each(lambda cfg: supervisor.start(cfg=cfg), items)


def stop(items: Iterable[Instance] | None = None) -> list[Outcome]:
    outcomes: list[Outcome] = []
    for instance in instances.all_instances() if items is None else items:
        try:
            outcomes.append(Outcome(instance, stopped=supervisor.stop(cfg=instance.settings())))
        except supervisor.SupervisorError as exc:
            outcomes.append(Outcome(instance, error=str(exc)))
    return outcomes


def while_stopped[T](apply: Callable[[], T]) -> tuple[T, list[Outcome]]:
    """Stop the running instances, call ``apply``, then start exactly those again.

    They are started again even when ``apply`` fails, on whatever code is then
    installed, so a failed update never leaves them down.
    """
    stopped = [o.instance for o in stop(running()) if o.stopped]
    try:
        result = apply()
    finally:
        outcomes = start(stopped)
    return result, outcomes

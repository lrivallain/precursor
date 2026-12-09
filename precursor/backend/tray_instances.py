"""The instances one tray drives (#569): their state, and actions on one of them.

One tray serves every registered instance. It reads each one's state on every
poll, so an instance added from the CLI shows on the next one; its actions go
through the supervisor with that instance's own settings, as
``precursor --instance <name> service …`` would.
"""

from __future__ import annotations

import logging
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from precursor.backend import desktop, instances, supervisor, supervisor_fleet
from precursor.backend.instances import Instance
from precursor.backend.logging_config import log_path

logger = logging.getLogger(__name__)

_MARK_RUNNING = "🟢"
_MARK_STOPPED = "⚪"
_MARK_ERROR = "🔴"


@dataclass(frozen=True)
class Row:
    """One instance as the last poll saw it."""

    instance: Instance
    status: supervisor.Status
    # Why its state couldn't be read (an invalid `.env`, say).
    error: str | None = None

    @property
    def running(self) -> bool:
        return self.status.running

    @property
    def label(self) -> str:
        name = self.instance.name
        if self.error:
            return f"{_MARK_ERROR} {name} — running, settings unreadable"
        state = self.status.state
        if self.running and state is not None:
            return f"{_MARK_RUNNING} {name} — :{state.port}"
        return f"{_MARK_STOPPED} {name} — stopped"


def poll() -> list[Row]:
    rows: list[Row] = []
    for instance in instances.all_instances():
        try:
            rows.append(Row(instance, supervisor_fleet.status_of(instance)))
        except Exception as exc:
            # Whatever one instance's files hold (a `.env` that isn't UTF-8, say),
            # it fails alone: the icon goes on showing the others.
            rows.append(
                Row(instance, supervisor.Status(False, None), str(exc) or type(exc).__name__)
            )
    return rows


def first_running(rows: list[Row]) -> Row | None:
    return next((row for row in rows if row.running), None)


def startable(rows: list[Row]) -> bool:
    """Whether "Start all" has anything to start (an unreadable one can't be)."""
    return any(not row.running and not row.error for row in rows)


def summary(rows: list[Row]) -> str:
    """The icon's title for several instances: how many run."""
    running = sum(row.running for row in rows)
    if running == 0:
        return "Precursor — stopped"
    return f"Precursor — {running} of {len(rows)} running"


def _raise_failures(outcomes: list[supervisor_fleet.Outcome]) -> None:
    if failed := supervisor_fleet.failures(outcomes):
        raise supervisor.SupervisorError(failed)


class Actions:
    """The menu's actions on one instance, or on all of them.

    ``background`` runs a slow action off the UI thread and reports a failure
    (the tray's busy state); ``notify`` reports a quick one.
    """

    def __init__(
        self,
        background: Callable[[str, Callable[[], object]], None],
        notify: Callable[[str, str], None],
    ) -> None:
        self._background = background
        self._notify = notify

    def start(self, instance: Instance) -> None:
        self._background(
            f"starting {instance.name}", lambda: supervisor.start(cfg=instance.settings())
        )

    def stop(self, instance: Instance) -> None:
        self._background(
            f"stopping {instance.name}", lambda: supervisor.stop(cfg=instance.settings())
        )

    def restart(self, instance: Instance) -> None:
        self._background(
            f"restarting {instance.name}", lambda: supervisor.restart(cfg=instance.settings())
        )

    def start_all(self) -> None:
        self._background("starting all", lambda: _raise_failures(supervisor_fleet.start()))

    def stop_all(self) -> None:
        self._background("stopping all", lambda: _raise_failures(supervisor_fleet.stop()))

    def open(self, row: Row) -> None:
        if row.status.state is not None:
            webbrowser.open(row.status.state.url)

    def reveal(self, instance: Instance) -> None:
        try:
            desktop.reveal(Path(instance.data_dir).resolve())
        except desktop.RevealError as exc:
            logger.error("Could not open %s's data folder: %s", instance.name, exc)
            self._notify("Could not open the data folder", str(exc))

    def open_log(self, row: Row) -> None:
        log_file = _log_file(row)
        try:
            desktop.open_file(log_file)
        except desktop.RevealError:
            # No log yet: its folder still says where to look.
            try:
                desktop.reveal(log_file.parent)
            except desktop.RevealError as exc:
                logger.error("Could not open %s's log: %s", row.instance.name, exc)
                self._notify("Could not open the log", str(exc))


def _log_file(row: Row) -> Path:
    state = row.status.state
    if state is not None and state.log_file:
        return Path(state.log_file)
    try:
        return log_path(cfg=row.instance.settings())
    except Exception:
        # Its `.env` is broken, which is what its log would explain.
        return Path(row.instance.data_dir) / "logs"

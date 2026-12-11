"""Every instance's state (#569), and what to do with one, without the tray.

The tray reads each instance's state on every poll for its icon and title; the
Precursor Manager (``manager/api.py``) reads the same rows and acts on them
through the helpers below. The tray's own menu only opens the manager.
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


def poll() -> list[Row]:
    return [row_of(instance) for instance in instances.all_instances()]


def row_of(instance: Instance) -> Row:
    try:
        return Row(instance, supervisor_fleet.status_of(instance))
    except Exception as exc:
        # Whatever one instance's files hold (a `.env` that isn't UTF-8, say),
        # it fails alone: the icon goes on showing the others.
        return Row(instance, supervisor.Status(False, None), str(exc) or type(exc).__name__)


def summary(rows: list[Row]) -> str:
    """The icon's title for several instances: how many run."""
    running = sum(row.running for row in rows)
    if running == 0:
        return "Precursor — stopped"
    return f"Precursor — {running} of {len(rows)} running"


class Actions:
    """The menu's actions; ``notify`` reports what failed."""

    def __init__(self, notify: Callable[[str, str], None]) -> None:
        self._notify = notify

    def open_manager(self) -> None:
        """Open Precursor Manager in a process of its own (see ``manager.launch``)."""
        from precursor.backend.manager import launch

        launch.spawn(self._notify)


def open_in_browser(row: Row) -> bool:
    """Open the running instance; ``False`` when it isn't running."""
    if row.status.state is None:
        return False
    webbrowser.open(row.status.state.url)
    return True


def reveal_data_dir(instance: Instance) -> None:
    desktop.reveal(Path(instance.data_dir).resolve())


def open_log_file(row: Row) -> None:
    """Open its log; with no log yet, its folder still says where to look."""
    path = log_file(row)
    try:
        desktop.open_file(path)
    except desktop.RevealError:
        desktop.reveal(path.parent)


def log_file(row: Row) -> Path:
    state = row.status.state
    if state is not None and state.log_file:
        return Path(state.log_file)
    try:
        return log_path(cfg=row.instance.settings())
    except Exception:
        # Its `.env` is broken, which is what its log would explain.
        return Path(row.instance.data_dir) / "logs"

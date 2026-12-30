"""What the manager page calls: ``window.pywebview.api.<method>()``.

pywebview runs each call on its own thread and hands JavaScript a promise. A
failure is an exception whose message the page shows as it is, so every one
raised here (``InstanceError``, ``SupervisorError``, ``AutostartError``,
``RevealError``...) reads as a sentence. A method that changes something
returns a fresh :class:`Snapshot`. The contract is mirrored by the page's
``frontend/src/manager/bridge.ts``.

Only public methods are exposed to the page: helpers stay module functions or
start with an underscore.
"""

from __future__ import annotations

import functools
import os
import threading
from collections.abc import Callable
from pathlib import Path
from typing import Concatenate, Literal, TypedDict

from precursor import __version__
from precursor.backend import desktop, instances, supervisor, supervisor_fleet, tray_instances
from precursor.backend.instances import Instance
from precursor.backend.manager import login_item
from precursor.backend.manager import update_settings as manager_updates
from precursor.backend.quick import settings as quick_settings

State = Literal["running", "stopped", "error"]

_TAIL_MAX_LINES = 1000
_TAIL_CHUNK_BYTES = 64 * 1024
# A log with no newline for this long is not worth reading further back.
_TAIL_MAX_BYTES = 1024 * 1024


class InstanceRow(TypedDict):
    name: str
    # What to show for it: `default`'s label, else its name.
    label: str
    is_default: bool
    port: int
    color: str
    state: State
    error: str | None
    # Its process is up, whatever its `.env` says now: what Stop needs.
    running: bool
    url: str | None
    version: str
    data_dir: str
    env_file: str
    log_file: str | None
    login_item: bool
    deletable_data: bool
    # "satellite": lends its tools to a gateway and serves its UI (ADR-0003).
    role: Literal["full", "satellite"]
    # A satellite's gateway, and whether its link is up now (None: not a satellite).
    gateway: str | None
    gateway_connected: bool | None


class Snapshot(TypedDict):
    instances: list[InstanceRow]
    named_colors: dict[str, str]
    suggested_port: int
    version: str


class LogTail(TypedDict):
    path: str | None
    lines: list[str]


def _serialised[**P, R](
    method: Callable[Concatenate[ManagerApi, P], R],
) -> Callable[Concatenate[ManagerApi, P], R]:
    """One change at a time: pywebview runs each call on a thread of its own,
    and two clicks must not, say, rename an instance while it starts."""

    def locked(self: ManagerApi, /, *args: P.args, **kwargs: P.kwargs) -> R:
        with self._changing:
            return method(self, *args, **kwargs)

    functools.update_wrapper(locked, method)
    return locked


class ManagerApi:
    """The bridge's methods, one per action of the window.

    Those that change something are :func:`_serialised`; reading (the
    snapshot, a log) and handing a file to the desktop are not.
    """

    def __init__(self) -> None:
        # Reentrant: a change returns `self.snapshot()`, and may grow to call another.
        self._changing = threading.RLock()

    def snapshot(self) -> Snapshot:
        return {
            "instances": [_describe(row) for row in tray_instances.poll()],
            "named_colors": dict(instances.NAMED_COLORS),
            "suggested_port": instances.suggest_port(),
            "version": __version__,
        }

    @_serialised
    def add(self, name: str, port: int | None, color: str) -> Snapshot:
        # A JavaScript number may arrive as a float: `.env` must get `9100`.
        instances.add(name, port=int(port) if port else None, color=color or "")
        return self.snapshot()

    @_serialised
    def rename(self, old: str, name: str) -> Snapshot:
        login_item.rename_with_login_item(old, name)
        return self.snapshot()

    @_serialised
    def set_color(self, name: str, color: str) -> Snapshot:
        instances.set_color(name, color)
        return self.snapshot()

    @_serialised
    def remove(self, name: str, delete_data: bool) -> Snapshot:
        login_item.refuse_running(_find(name))
        with login_item.lifted(name):
            instances.remove(name, delete_data=bool(delete_data))
        return self.snapshot()

    @_serialised
    def start(self, name: str) -> Snapshot:
        supervisor.start(cfg=_find(name).settings())
        return self.snapshot()

    @_serialised
    def stop(self, name: str) -> Snapshot:
        supervisor.stop(cfg=_find(name).stop_settings())
        return self.snapshot()

    @_serialised
    def restart(self, name: str) -> Snapshot:
        supervisor.restart(cfg=_find(name).settings())
        return self.snapshot()

    @_serialised
    def start_all(self) -> Snapshot:
        supervisor_fleet.raise_failures(supervisor_fleet.start())
        return self.snapshot()

    @_serialised
    def stop_all(self) -> Snapshot:
        supervisor_fleet.raise_failures(supervisor_fleet.stop())
        return self.snapshot()

    @_serialised
    def set_login_item(self, name: str, enabled: bool) -> Snapshot:
        login_item.set_enabled(_find(name), bool(enabled))
        return self.snapshot()

    def open(self, name: str) -> None:
        if not tray_instances.open_in_browser(tray_instances.row_of(_find(name))):
            raise supervisor.SupervisorError(f"{name} is not running: start it first.")

    def manage_sharing(self, name: str) -> None:
        """A satellite's own area (what it shares), in a window with a folder picker."""
        from precursor.backend.manager import sharing

        try:
            sharing.open_window(_find(name))
        except sharing.SharingError as exc:
            raise supervisor.SupervisorError(str(exc)) from exc

    def reveal(self, name: str) -> None:
        tray_instances.reveal_data_dir(_find(name))

    def open_log(self, name: str) -> None:
        tray_instances.open_log_file(tray_instances.row_of(_find(name)))

    def edit_env(self, name: str) -> None:
        # `default` may have none yet: an empty one is where its settings go.
        desktop.edit_text(
            instances.env_file_of(_find(name)),
            create_with="# Precursor settings for this instance (PRECURSOR_*).\n",
        )

    def quick_prompt(self) -> quick_settings.QuickPromptInfo:
        return quick_settings.describe()

    @_serialised
    def set_quick_prompt(
        self, enabled: bool, shortcut: str, target: str = ""
    ) -> quick_settings.QuickPromptInfo:
        return quick_settings.update(bool(enabled), str(shortcut), str(target or ""))

    def update_settings(self) -> manager_updates.UpdateSettingsInfo:
        return manager_updates.describe()

    @_serialised
    def set_update_settings(
        self, channel: str, checks_enabled: bool, notifications_enabled: bool
    ) -> manager_updates.UpdateSettingsInfo:
        return manager_updates.update(str(channel), checks_enabled, notifications_enabled)

    def log_tail(self, name: str, lines: int) -> LogTail:
        path = tray_instances.log_file(tray_instances.row_of(_find(name)))
        return {"path": str(path), "lines": tail(path, int(lines))}


def _find(name: str) -> Instance:
    instance = instances.find(name)
    if instance is None:
        raise instances.InstanceError(f"Unknown instance {name!r}.")
    return instance


def _satellite_facts(instance: Instance, *, running: bool) -> tuple[str | None, bool | None]:
    """A satellite's gateway and whether its link is up; ``(None, None)`` otherwise."""
    if instance.role != instances.SATELLITE:
        return None, None
    from precursor.backend.services.satellite_node import config
    from precursor.backend.services.satellite_node.runtime import read_link_state

    try:
        paired = config.load(instance.data_dir)
    except config.ConfigError:
        paired = None
    link = read_link_state(instance.data_dir) if running else None
    return (paired.url if paired else None), bool(link and link.connected)


def _settings_error(instance: Instance) -> str | None:
    try:
        instance.settings()
    except instances.InstanceError as exc:
        return str(exc)
    return None


def _is_running(row: tray_instances.Row) -> bool:
    # Also one run in a terminal: no runtime state, but it holds its data.
    return row.running or instances.data_dir_in_use(row.instance.data_dir)


def state_of(row: tray_instances.Row) -> tuple[State, str | None]:
    """How the window shows an instance's state, and why it is in error."""
    # A stopped instance whose `.env` is broken polls as plainly stopped.
    error = row.error or _settings_error(row.instance)
    running = _is_running(row)
    return ("error" if error else "running" if running else "stopped"), error


def _describe(row: tray_instances.Row) -> InstanceRow:
    instance = row.instance
    state, error = state_of(row)
    recorded = row.status.state if row.running else None
    gateway, connected = _satellite_facts(instance, running=_is_running(row))
    return {
        "name": instance.name,
        "label": instance.shown_name,
        "is_default": instance.name == instances.DEFAULT,
        "port": recorded.port if recorded else instances.port_of(instance),
        "color": instance.color,
        "state": state,
        "error": error,
        "running": _is_running(row),
        "url": recorded.url if recorded else None,
        "version": recorded.version if recorded else "",
        "data_dir": instance.data_dir,
        "env_file": str(instances.env_file_of(instance)),
        "log_file": str(tray_instances.log_file(row)),
        "login_item": login_item.installed(instance.name),
        "deletable_data": instances.owns_data(instance),
        "role": "satellite" if instance.role == instances.SATELLITE else "full",
        "gateway": gateway,
        "gateway_connected": connected,
    }


def tail(path: Path, lines: int) -> list[str]:
    """The last ``lines`` lines of ``path``, read back from its end, not whole."""
    lines = max(1, min(lines, _TAIL_MAX_LINES))
    data = b""
    start = 0
    try:
        with path.open("rb") as handle:
            start = handle.seek(0, os.SEEK_END)
            while start > 0 and data.count(b"\n") <= lines and len(data) < _TAIL_MAX_BYTES:
                step = min(_TAIL_CHUNK_BYTES, start)
                start -= step
                handle.seek(start)
                data = handle.read(step) + data
    except OSError:
        return []
    text = data.decode("utf-8", errors="replace").splitlines()
    # Read from mid-file, the first line is only its end.
    return (text[1:] if start > 0 else text)[-lines:]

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

import os
from pathlib import Path
from typing import Literal, TypedDict

from precursor import __version__
from precursor.backend import desktop, instances, supervisor, supervisor_fleet, tray_instances
from precursor.backend.instances import Instance
from precursor.backend.manager import login_item

State = Literal["running", "stopped", "error"]

_TAIL_MAX_LINES = 1000
_TAIL_CHUNK_BYTES = 64 * 1024
# A log with no newline for this long is not worth reading further back.
_TAIL_MAX_BYTES = 1024 * 1024


class InstanceRow(TypedDict):
    name: str
    is_default: bool
    port: int
    color: str
    state: State
    error: str | None
    url: str | None
    version: str
    data_dir: str
    env_file: str
    log_file: str | None
    login_item: bool
    deletable_data: bool


class Snapshot(TypedDict):
    instances: list[InstanceRow]
    named_colors: dict[str, str]
    suggested_port: int
    version: str


class LogTail(TypedDict):
    path: str | None
    lines: list[str]


class ManagerApi:
    """The bridge's methods, one per action of the window."""

    def snapshot(self) -> Snapshot:
        return {
            "instances": [_describe(row) for row in tray_instances.poll()],
            "named_colors": dict(instances.NAMED_COLORS),
            "suggested_port": instances.suggest_port(),
            "version": __version__,
        }

    def add(self, name: str, port: int | None, color: str) -> Snapshot:
        # A JavaScript number may arrive as a float: `.env` must get `9100`.
        instances.add(name, port=int(port) if port else None, color=color or "")
        return self.snapshot()

    def rename(self, old: str, name: str) -> Snapshot:
        _refuse_running(_find(old))
        with login_item.lifted(old) as had:
            renamed = instances.rename(old, name)
        if had:
            try:
                login_item.reinstall_stopped(renamed.name)
            except Exception as exc:
                raise instances.InstanceError(
                    f"Renamed to {renamed.name!r}, but its login item could not be "
                    f"registered again: {exc}. Switch “Start at login” on to retry."
                ) from exc
        return self.snapshot()

    def set_color(self, name: str, color: str) -> Snapshot:
        instances.set_color(name, color)
        return self.snapshot()

    def remove(self, name: str, delete_data: bool) -> Snapshot:
        _refuse_running(_find(name))
        with login_item.lifted(name):
            instances.remove(name, delete_data=bool(delete_data))
        return self.snapshot()

    def start(self, name: str) -> Snapshot:
        supervisor.start(cfg=_find(name).settings())
        return self.snapshot()

    def stop(self, name: str) -> Snapshot:
        supervisor.stop(cfg=_find(name).settings())
        return self.snapshot()

    def restart(self, name: str) -> Snapshot:
        supervisor.restart(cfg=_find(name).settings())
        return self.snapshot()

    def start_all(self) -> Snapshot:
        _raise_failures(supervisor_fleet.start())
        return self.snapshot()

    def stop_all(self) -> Snapshot:
        _raise_failures(supervisor_fleet.stop())
        return self.snapshot()

    def set_login_item(self, name: str, enabled: bool) -> Snapshot:
        login_item.set_enabled(_find(name), bool(enabled))
        return self.snapshot()

    def open(self, name: str) -> None:
        if not tray_instances.open_in_browser(tray_instances.row_of(_find(name))):
            raise supervisor.SupervisorError(f"{name} is not running: start it first.")

    def reveal(self, name: str) -> None:
        tray_instances.reveal_data_dir(_find(name))

    def open_log(self, name: str) -> None:
        tray_instances.open_log_file(tray_instances.row_of(_find(name)))

    def edit_env(self, name: str) -> None:
        path = instances.env_file_of(_find(name))
        if not path.exists():
            # `default` may have none yet: an empty one is where its settings go.
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# Precursor settings for this instance (PRECURSOR_*).\n", "utf-8")
        desktop.edit_text(path)

    def log_tail(self, name: str, lines: int) -> LogTail:
        path = tray_instances.log_file(tray_instances.row_of(_find(name)))
        return {"path": str(path), "lines": tail(path, int(lines))}


def _find(name: str) -> Instance:
    instance = instances.find(name)
    if instance is None:
        raise instances.InstanceError(f"Unknown instance {name!r}.")
    return instance


def _refuse_running(instance: Instance) -> None:
    """Before its login item is touched: dropping it would stop a running one."""
    state, _ = instances.state_of(instance)
    if state != "stopped":
        raise instances.InstanceError(f"{instance.name} is running: stop it first.")


def _raise_failures(outcomes: list[supervisor_fleet.Outcome]) -> None:
    if failed := supervisor_fleet.failures(outcomes):
        raise supervisor.SupervisorError(failed)


def _settings_error(instance: Instance) -> str | None:
    try:
        instance.settings()
    except instances.InstanceError as exc:
        return str(exc)
    return None


def _describe(row: tray_instances.Row) -> InstanceRow:
    instance = row.instance
    # A stopped instance whose `.env` is broken polls as plainly stopped.
    error = row.error or _settings_error(instance)
    recorded = row.status.state if row.running else None
    # Also one run in a terminal: no runtime state, but it holds its data.
    running = row.running or instances.data_dir_in_use(instance.data_dir)
    state: State = "error" if error else "running" if running else "stopped"
    return {
        "name": instance.name,
        "is_default": instance.name == instances.DEFAULT,
        "port": recorded.port if recorded else instances.port_of(instance),
        "color": "" if instance.name == instances.DEFAULT else instance.color,
        "state": state,
        "error": error,
        "url": recorded.url if recorded else None,
        "version": recorded.version if recorded else "",
        "data_dir": instance.data_dir,
        "env_file": str(instances.env_file_of(instance)),
        "log_file": str(tray_instances.log_file(row)),
        "login_item": login_item.installed(instance.name),
        "deletable_data": instances.owns_data(instance),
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

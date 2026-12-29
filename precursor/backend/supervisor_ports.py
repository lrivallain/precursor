"""Which port a supervised instance runs on, and where that choice is recorded.

Split out of :mod:`precursor.backend.supervisor`. Every function takes the
instance's settings (``cfg``; ``None`` is the instance this process runs as),
so one process can settle ports for several instances (``instances.py``).

The supervisor's own helpers (``working_dir``, ``instance_settings``,
``status``) are reached through the module at call time, so a test that
patches them on :mod:`supervisor` patches them here too.
"""

from __future__ import annotations

import os
import socket
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

from precursor.backend.config import Settings, get_settings
from precursor.backend.instances import DEFAULT, env_file_port, refuse_satellite

# The setting that pins the port, in both the environment and the instance `.env`.
PORT_ENV_VAR = "PRECURSOR_PORT"


def _supervisor() -> ModuleType:
    from precursor.backend import supervisor

    return supervisor


def env_file(cfg: Settings | None = None) -> Path:
    """The ``.env`` the supervised instance reads.

    A named instance carries its own, in its data directory (``instances.py``);
    ``default`` reads the one in its working directory.
    """
    s = cfg or get_settings()
    if s.instance != DEFAULT:
        return Path(s.data_dir) / ".env"
    return Path(_supervisor().working_dir(cfg)) / ".env"


def port_is_pinned(cfg: Settings | None = None) -> bool:
    """Whether somebody chose the port deliberately, rather than defaulting to it.

    A deliberate choice is one to honour or fail loudly about — moving it would
    break whatever depends on that number. The default is only a starting guess,
    so it may be bumped when the port turns out to be taken.
    """
    # The environment pins the port of this process's own instance only.
    own = cfg is None or cfg.instance == get_settings().instance
    if own and os.environ.get(PORT_ENV_VAR, "").strip():
        return True
    return env_file_port(env_file(cfg)) is not None


def other_instances_ports(cfg: Settings | None = None) -> dict[int, str]:
    """The ports pinned by the *other* registered instances, and their names.

    A port another instance owns is never ours to take, even while that
    instance is stopped: it would fail to start later, on its own port.
    """
    from precursor.backend import instances

    name = (cfg or get_settings()).instance
    return {instances.port_of(i): i.name for i in instances.all_instances() if i.name != name}


def refuse_other_instances_port(port: int, cfg: Settings | None = None) -> None:
    owner = other_instances_ports(cfg).get(port)
    if owner is not None:
        raise _supervisor().SupervisorError(
            f"Port {port} belongs to the instance {owner!r}. Give this instance its "
            "own port in its .env (PRECURSOR_PORT)."
        )


def free_port(host: str, preferred: int, cfg: Settings | None = None) -> int:
    """The first bindable port at or above ``preferred`` no other instance owns."""
    from precursor.backend.__main__ import _resolve_port

    avoid = frozenset(other_instances_ports(cfg))
    try:
        return _resolve_port(host, preferred, strict=False, avoid=avoid)
    except SystemExit as exc:  # exhausted the scan window
        raise _supervisor().SupervisorError(str(exc)) from exc


def persist_port(port: int, cfg: Settings | None = None) -> Path:
    """Write ``PRECURSOR_PORT`` into the instance's ``.env`` and return its path.

    The login item is started by launchd/systemd with no arguments, so the port
    has to live somewhere the child re-reads on its own — and the instance's
    ``.env`` is exactly the file it already loads. Recording it also makes the
    choice sticky: the URL stays the same across restarts and reboots instead
    of drifting with whatever else happens to hold a port that day.
    """
    path = env_file(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines = []

    assignment = f"{PORT_ENV_VAR}={port}"
    for index, line in enumerate(lines):
        key, sep, _ = line.strip().partition("=")
        if sep and key.strip().upper() == PORT_ENV_VAR:
            lines[index] = assignment
            break
    else:
        if lines and lines[-1].strip():
            lines.append("")
        lines += [
            "# Picked by `precursor service install` — the default port was busy.",
            assignment,
        ]

    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    get_settings.cache_clear()
    return path


@dataclass(frozen=True)
class PortReservation:
    """The port a fresh install settled on, and where it was recorded."""

    port: int
    moved_from: int | None = None
    env_file: str | None = None


def reserve_port(
    *, host: str | None = None, port: int | None = None, cfg: Settings | None = None
) -> PortReservation:
    """Settle on a port the instance can actually bind, before registering it.

    Installing is most people's *first* run, and 8000 is a popular port: some
    other dev server holding it used to leave the login item crash-looping
    against ``--strict-port`` and the installer reporting nothing but "did not
    come up". So an unpinned default that is already taken is moved to the next
    free port and written to ``.env``, while a port somebody actually chose is
    left alone — a deliberate choice deserves an error, not a silent move.
    """
    # A login item runs the app: a satellite has none (ADR-0003).
    refuse_satellite(cfg.instance if cfg is not None else get_settings().instance)
    sup = _supervisor()
    settings = sup.instance_settings(cfg)
    host = host or settings.host
    current = sup.status(cfg)
    if port is None and current.running and current.state is not None:
        # Already serving: adopt its port rather than reserving a second one.
        return PortReservation(port=current.state.port)

    desired = port if port is not None else settings.port
    refuse_other_instances_port(desired, cfg)
    if port_free_for(host, desired):
        if port is not None and port != settings.port:
            return PortReservation(port=port, env_file=str(persist_port(port, cfg)))
        return PortReservation(port=desired)

    if port is not None or port_is_pinned(cfg):
        raise sup.SupervisorError(
            f"Port {desired} is already in use by something Precursor didn't start. "
            "Free it, or install on another port with "
            "`precursor service install --port <port>`."
        )

    chosen = free_port(host, desired + 1, cfg)
    return PortReservation(port=chosen, moved_from=desired, env_file=str(persist_port(chosen, cfg)))


def port_free_for(host: str, port: int) -> bool:
    from precursor.backend.__main__ import _port_free

    return _port_free(loopback_host(host), port)


def port_responds(host: str, port: int, *, timeout: float = 0.5) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def loopback_host(host: str) -> str:
    return "127.0.0.1" if host in ("0.0.0.0", "::", "") else host

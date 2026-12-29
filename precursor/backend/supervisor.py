"""Background-instance supervisor for the ``precursor service`` commands.

Precursor normally runs in the foreground of a terminal. That is fine for
development, but it makes "have it there when I log in" a chore: something has
to own the process, remember where it landed, and be able to stop or replace it
later. This module is that owner.

It keeps a single **runtime state file** (``<data_dir>/runtime.json``) recording
the detached child's pid, host and port. Everything else — ``status``, ``stop``,
``restart``, the tray icon — is derived from that file plus a liveness probe, so
there is exactly one source of truth and no port guessing.

Scope is one instance *per data directory*. A source checkout keeps its data
beside the code, so every worktree supervises its own instance and dev servers
on auto-bumped ports never collide with the installed one. Named instances
(``instances.py``) each have their own data directory: every public function
takes that instance's settings as ``cfg`` (``None`` is the instance this
process runs as), so one process — the CLI's ``--all``, the tray — can drive
several. Port logic lives in :mod:`precursor.backend.supervisor_ports`.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from precursor.backend import winproc
from precursor.backend.clock import utcnow
from precursor.backend.config import Settings, get_settings
from precursor.backend.instances import DEFAULT, EXPORTED_VARS, INSTANCE_ENV_VAR
from precursor.backend.supervisor_ports import (
    PortReservation,
    free_port,
    loopback_host,
    persist_port,
    port_is_pinned,
    refuse_other_instances_port,
    reserve_port,
)
from precursor.backend.supervisor_ports import port_responds as _port_responds

logger = logging.getLogger(__name__)

# How long to wait for a freshly spawned instance to accept connections before
# giving up and reporting the log file. Generous: the first start of a new
# version applies Alembic migrations.
_START_TIMEOUT_SECONDS = 90.0
# How long to wait for a graceful SIGTERM before escalating to SIGKILL.
_STOP_TIMEOUT_SECONDS = 20.0

# Re-exported: callers and tests reach the port helpers through this module.
__all__ = ["PortReservation", "free_port", "persist_port", "port_is_pinned", "reserve_port"]


class SupervisorError(RuntimeError):
    """A start/stop operation could not be completed."""


@dataclass(frozen=True)
class RuntimeState:
    """What the supervisor recorded about the instance it started."""

    pid: int
    host: str
    port: int
    url: str
    version: str
    started_at: str
    log_file: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "pid": self.pid,
            "host": self.host,
            "port": self.port,
            "url": self.url,
            "version": self.version,
            "started_at": self.started_at,
            "log_file": self.log_file,
        }


@dataclass(frozen=True)
class Status:
    running: bool
    state: RuntimeState | None
    # Set when a state file exists but the process behind it is gone.
    stale: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {
            "running": self.running,
            "stale": self.stale,
            **({"instance": self.state.as_dict()} if self.state else {}),
        }


def _cfg(cfg: Settings | None) -> Settings:
    return cfg if cfg is not None else get_settings()


def _state_path(cfg: Settings | None = None) -> Path:
    return Path(_cfg(cfg).runtime_state_file)


def _log_path(cfg: Settings | None = None) -> Path:
    """The instance log — written by the app process itself, in every mode.

    See :mod:`precursor.backend.logging_config`: the running app owns this file
    through a rotating handler, so it is the same path whether the process was
    started here, in a terminal, or by a launchd/systemd login item.
    """
    from precursor.backend.logging_config import log_path

    return log_path(cfg=cfg)


def _stdio_capture_path(cfg: Settings | None = None) -> Path:
    """Where a detached child's raw stdout/stderr is parked.

    Deliberately *not* :func:`_log_path`. The child configures the rotating file
    handler itself, so piping its stderr into the same file would write every
    line twice — and the pipe, unlike the handler, is never rotated. What lands
    here is only what logging can't catch: an import error, a traceback from
    before ``configure_logging`` ran, a native crash. The launchd/systemd
    equivalents (``launchd.app.err.log``, the journal) play the same role.
    """
    return Path(_cfg(cfg).logs_dir) / "precursor.out.log"


# Nothing prunes a pipe, and we only ever hold this one between starts, so a
# start is the one safe moment to cap it. Small on purpose: it holds crash
# output, not a log.
_CAPTURE_MAX_BYTES = 1024 * 1024


def _trim_capture(path: Path) -> None:
    """Drop an oversized stdio capture before handing it to a new child.

    Only ever called with no supervised child running (``start`` returns early
    otherwise), so truncating cannot pull the file out from under a live writer.
    """
    with contextlib.suppress(OSError):
        if path.is_file() and path.stat().st_size > _CAPTURE_MAX_BYTES:
            path.unlink()


def working_dir(cfg: Settings | None = None) -> Path:
    """The directory a supervised instance should run in.

    A launcher hands the process its own working directory — ``/`` for a launchd
    agent — so one has to be chosen explicitly. It matters beyond tidiness in a
    source checkout, where the default database URL is *relative*
    (``./precursor.db``): anchoring anywhere else would quietly give the
    supervised instance a different database than ``uv run precursor`` uses in
    the same clone. So a checkout anchors at the repo root, and an installed
    wheel — whose defaults are already absolute — at its data directory.
    """
    from precursor.backend.config import is_source_checkout

    if is_source_checkout():
        return Path(__file__).resolve().parents[2]
    return Path(_cfg(cfg).data_dir).resolve()


def instance_settings(cfg: Settings | None = None) -> Settings:
    """Settings as the *supervised child* will resolve them.

    ``pydantic-settings`` reads ``.env`` relative to the process working
    directory, but the CLI and the tray can be invoked from anywhere while the
    instance always runs in :func:`working_dir`. Resolving from the caller's
    directory would make the port depend on where you happened to type the
    command — and then hand the child an explicit ``--port`` that overrides the
    ``.env`` it would have read itself.

    Settings passed in (``Instance.settings()``) already read the instance's
    own ``.env``, so they are returned as they are.
    """
    if cfg is not None:
        return cfg
    from precursor.backend.supervisor_ports import env_file

    path = env_file()
    if path.is_file():
        return Settings(_env_file=path)
    return get_settings()


def _read_state(cfg: Settings | None = None) -> RuntimeState | None:
    path = _state_path(cfg)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if not isinstance(raw, dict):
        return None
    try:
        return RuntimeState(
            pid=int(raw["pid"]),
            host=str(raw["host"]),
            port=int(raw["port"]),
            url=str(raw["url"]),
            version=str(raw.get("version", "")),
            started_at=str(raw.get("started_at", "")),
            log_file=str(raw.get("log_file", "")),
        )
    except (KeyError, TypeError, ValueError):
        return None


def _write_state(state: RuntimeState, cfg: Settings | None = None) -> None:
    path = _state_path(cfg)
    path.parent.mkdir(parents=True, exist_ok=True)
    # Write-then-rename so a reader (the tray polls this file) never observes a
    # half-written record.
    # One temp file per process: a satellite records itself while the
    # supervisor that started it does too, and two writers of one temp file
    # would have one rename fail.
    tmp = path.with_suffix(f".json.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(state.as_dict(), indent=2), encoding="utf-8")
    tmp.replace(path)


def _clear_state(*, only_if_pid: int | None = None, cfg: Settings | None = None) -> None:
    """Remove the runtime state file.

    ``only_if_pid`` guards against a losing process deleting the record of a
    *different*, healthy instance — which is how ``service status`` ends up
    reporting "not running" while something is plainly serving.
    """
    if only_if_pid is not None:
        state = _read_state(cfg)
        if state is not None and state.pid != only_if_pid:
            return
    with contextlib.suppress(OSError):
        _state_path(cfg).unlink()


def managed_unit(cfg: Settings | None = None) -> Any | None:
    """The login item that owns this instance's lifecycle, if there is one.

    When a launchd agent or systemd unit is installed, *it* is the supervisor:
    killing the process is precisely what its KeepAlive/Restart directive exists
    to undo. So stop and restart have to be asked of the service manager. Doing
    it directly means the manager immediately starts a replacement while we
    start our own, and the two race for the port — one wins, the loser retries
    on a throttle forever.

    Each instance has its own login item (``autostart.app_unit``), so stopping
    one never stops another.
    """
    try:
        from precursor.backend import autostart

        unit = autostart.app_unit(_cfg(cfg).instance)
        return unit if autostart.info(unit).controllable else None
    except Exception:  # pragma: no cover - never let this break start/stop
        logger.debug("Could not determine the autostart unit", exc_info=True)
        return None


def _pid_alive(pid: int) -> bool:
    """Whether ``pid`` still exists (not whether it is *our* process)."""
    if pid <= 0:
        return False
    if os.name == "nt":  # pragma: no cover - Windows-only path
        # Not `tasklist`: the tray polls this every few seconds from a process
        # with no console, and each spawn would flash one on screen.
        return winproc.pid_alive(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        # Exists but belongs to someone else.
        return True
    return True


def pid_alive(pid: int) -> bool:
    """Public face of :func:`_pid_alive`, for the tray's own bookkeeping."""
    return _pid_alive(pid)


def status(cfg: Settings | None = None) -> Status:
    """Report whether the supervised instance is alive, healing stale state."""
    state = _read_state(cfg)
    if state is None:
        return Status(running=False, state=None)
    if not _pid_alive(state.pid):
        # The process died (crash, reboot, `kill`). Don't leave a state file
        # claiming a port that something else may now own.
        _clear_state(cfg=cfg)
        return Status(running=False, state=state, stale=True)
    return Status(running=True, state=state)


def _child_command(port: int, host: str, *, log_level: str) -> list[str]:
    # `-m precursor.backend` rather than the `precursor` console script: the
    # running interpreter is guaranteed to have the package importable, while a
    # console script may not be on a launchd/systemd PATH. The *console* one:
    # started from the tray or a login item, this process is `pythonw`.
    return [
        winproc.console_interpreter(),
        "-m",
        "precursor.backend",
        "--host",
        host,
        "--port",
        str(port),
        "--strict-port",
        "--log-level",
        log_level,
    ]


def child_env(cfg: Settings | None = None) -> dict[str, str]:
    """The environment a detached instance runs with.

    The instance's own variables are set explicitly rather than inherited: the
    caller may run as another instance (``--all``, the tray), and the stdio MCP
    servers the child spawns inherit them in turn.

    Its stdout is a file, and on Windows Python encodes a redirected stream in
    the ANSI code page — so the first non-Latin-1 character anything prints
    (the startup banner has one) would raise. UTF-8 matches every other log.
    """
    s = _cfg(cfg)
    env = dict(os.environ)
    if s.instance != (os.environ.get(INSTANCE_ENV_VAR, "").strip() or DEFAULT):
        # The caller's own port (an override, or the one it bound): not ours.
        env.pop("PRECURSOR_PORT", None)
    if cfg is not None or s.instance != DEFAULT:
        env = {k: v for k, v in env.items() if k not in EXPORTED_VARS}
        env.update({"PRECURSOR_DATA_DIR": s.data_dir, "PRECURSOR_DATABASE_URL": s.database_url})
    if s.instance != DEFAULT:
        from precursor.backend.supervisor_ports import env_file

        env.update(
            {
                INSTANCE_ENV_VAR: s.instance,
                "PRECURSOR_ENV_FILE": str(env_file(cfg)),
                "PRECURSOR_INSTANCE_COLOR": s.instance_color,
            }
        )
    return {**env, "PYTHONIOENCODING": "utf-8"}


def _instance_args(cfg: Settings | None) -> list[str]:
    # Explicit even for `default`: the child would otherwise inherit whichever
    # instance the caller runs as.
    return ["--instance", _cfg(cfg).instance]


def start(
    *,
    host: str | None = None,
    port: int | None = None,
    log_level: str | None = None,
    cfg: Settings | None = None,
) -> Status:
    """Start a detached instance, or return the existing one untouched.

    Starting is idempotent on purpose: a login item, a tray click and a manual
    ``precursor service start`` can all race, and none of them should end up
    with two instances fighting over one database.
    """
    from precursor.backend.instances import data_dir_in_use

    current = status(cfg)
    if current.running:
        return current

    if data_dir_in_use(_cfg(cfg).data_dir):
        # A process holds the data directory without having recorded itself:
        # `precursor` run in a terminal. A second one would share its database.
        raise SupervisorError(
            f"Another Precursor is using {_cfg(cfg).data_dir} (running outside the "
            "service, or being removed). Stop it there first."
        )

    settings = instance_settings(cfg)
    explicit_port = port is not None
    from precursor.backend.services.satellite_node.service import serve_host

    host = serve_host(host or settings.host, _cfg(cfg).instance)
    port = port if port is not None else settings.port
    log_level = log_level or settings.log_level
    refuse_other_instances_port(port, cfg)

    # A registered login item owns the process. Ask it to start rather than
    # spawning a second one it would then fight for the port. An explicit
    # host/port override is the exception: the unit has its own configuration,
    # so honouring the override means running it ourselves.
    defaults = (settings.host, settings.port, settings.log_level)
    unit = managed_unit(cfg) if (host, port, log_level) == defaults else None
    if unit is not None:
        from precursor.backend import autostart

        autostart.start_unit(unit)
        settled = _await_state(port=port, host=host, cfg=cfg)
        if settled.running:
            return settled
        detail = (
            f" Port {port} is held by something Precursor didn't start — free it, or move "
            "Precursor with `precursor service install --port <port>`."
            if _port_responds(loopback_host(host), port)
            else ""
        )
        raise SupervisorError(
            f"The {unit.title} login item did not come up on port {port}. "
            f"See {_log_path(cfg)}.{detail}"
        )

    if _port_responds(loopback_host(host), port):
        if explicit_port or port_is_pinned(cfg):
            raise SupervisorError(
                f"Port {port} is already in use by something Precursor didn't start. "
                "Free it, or pick another with --port."
            )
        # Nobody chose this port — it is just the default, and a first run
        # shouldn't fail because some other dev server got to 8000 first.
        bumped = free_port(host, port + 1, cfg)
        logger.warning("Port %s is in use — starting Precursor on %s instead.", port, bumped)
        port = bumped

    log_file = _log_path(cfg)
    capture = _stdio_capture_path(cfg)
    capture.parent.mkdir(parents=True, exist_ok=True)
    _trim_capture(capture)
    handle = capture.open("ab")
    try:
        handle.write(f"\n--- precursor service start {utcnow().isoformat()} ---\n".encode())
        handle.flush()
        proc = winproc.spawn_detached(
            _child_command(port, host, log_level=log_level),
            stdout=handle,
            stderr=subprocess.STDOUT,
            stdin=subprocess.DEVNULL,
            cwd=str(working_dir(cfg)),
            env=child_env(cfg),
        )
    finally:
        handle.close()

    connect_host = "127.0.0.1" if host in ("0.0.0.0", "::", "") else host
    deadline = time.monotonic() + _START_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            # The capture, not the log: a process that died this early usually
            # never got as far as configuring the file handler.
            raise SupervisorError(
                f"Precursor exited immediately (code {proc.returncode}). See {capture}."
            )
        if _port_responds(connect_host, port):
            break
        time.sleep(0.25)
    else:
        with contextlib.suppress(Exception):
            proc.terminate()
        raise SupervisorError(
            f"Precursor did not start listening on {connect_host}:{port} within "
            f"{int(_START_TIMEOUT_SECONDS)}s. See {log_file}."
        )

    from precursor import __version__

    state = RuntimeState(
        pid=proc.pid,
        host=host,
        port=port,
        url=f"http://{connect_host}:{port}/",
        version=__version__,
        started_at=utcnow().isoformat(),
        log_file=str(log_file),
    )
    _write_state(state, cfg)
    return Status(running=True, state=state)


def _await_state(
    *,
    port: int,
    host: str,
    timeout: float = _START_TIMEOUT_SECONDS,
    cfg: Settings | None = None,
) -> Status:
    """Wait for a service-manager-started instance to publish its state.

    The unit's own process writes ``runtime.json`` once it is listening (see
    :func:`run_foreground`), so the supervisor watches for that rather than
    guessing a pid it never spawned.
    """
    connect_host = loopback_host(host)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        current = status(cfg)
        if current.running and _port_responds(connect_host, current.state.port, timeout=0.3):  # type: ignore[union-attr]
            return current
        time.sleep(0.25)
    return status(cfg)


def stop(*, timeout: float = _STOP_TIMEOUT_SECONDS, cfg: Settings | None = None) -> bool:
    """Stop the supervised instance. Returns False if it wasn't running."""
    unit = managed_unit(cfg)
    if unit is not None:
        from precursor.backend import autostart

        was_running = status(cfg).running
        # Boot the job out rather than signalling it: a plain kill is exactly
        # what KeepAlive undoes, and the replacement would then collide with
        # whatever starts next.
        autostart.stop_unit(unit)
        from precursor.backend.instances import data_dir_in_use

        # Until the process is gone, not only its record: it holds the data
        # directory's claim until it exits, and a start before that is refused.
        # Not when it wasn't running: the claim is then a terminal run's, which
        # the login item yielded to and which stopping it never releases.
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            claimed = was_running and data_dir_in_use(_cfg(cfg).data_dir)
            if not status(cfg).running and not claimed:
                break
            time.sleep(0.2)
        else:
            if not status(cfg).running:
                # A claim with no pid on record: nobody may act as if it stopped
                # (an update would replace the install under it).
                raise SupervisorError(
                    f"The {unit.title} login item did not stop within {int(timeout)}s. "
                    f"See {_log_path(cfg)}."
                )
            # The recorded pid outlived the job: a run started with an override
            # (`service start --port`), which the unit never owned. Signal it.
            return _stop_recorded(timeout, cfg)
        _clear_state(cfg=cfg)
        return was_running
    return _stop_recorded(timeout, cfg)


def _stop_recorded(timeout: float, cfg: Settings | None) -> bool:
    """Stop the process ``runtime.json`` records, gracefully then not."""
    current = status(cfg)
    if not current.running or current.state is None:
        _clear_state(cfg=cfg)
        return False

    pid = current.state.pid
    try:
        if os.name == "nt":  # pragma: no cover - Windows-only path
            # Ctrl+Break is the graceful path: uvicorn shuts down on SIGBREAK.
            # `taskkill` without /F can't be it — a windowless process has no
            # window to receive WM_CLOSE, so it refuses and we'd only ever get
            # here the hard way, after the full timeout.
            winproc.interrupt(pid)
        else:
            os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        _clear_state(cfg=cfg)
        return False

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not _pid_alive(pid):
            _clear_state(cfg=cfg)
            return True
        time.sleep(0.2)

    # Graceful shutdown overran (a wedged SSE stream, say) — insist.
    with contextlib.suppress(ProcessLookupError, OSError):
        if os.name == "nt":  # pragma: no cover - Windows-only path
            winproc.kill_tree(pid)
        else:
            os.kill(pid, signal.SIGKILL)
    _clear_state(cfg=cfg)
    return True


def restart(
    *,
    host: str | None = None,
    port: int | None = None,
    log_level: str | None = None,
    cfg: Settings | None = None,
) -> Status:
    s = instance_settings(cfg)
    overridden = any(
        value is not None and value != default
        for value, default in ((host, s.host), (port, s.port), (log_level, s.log_level))
    )
    unit = managed_unit(cfg) if not overridden else None
    if unit is not None:
        from precursor.backend import autostart

        # One atomic operation, so nothing can claim the port in the gap
        # between the old process dying and the new one binding — which is
        # exactly the race a stop-then-start loses.
        autostart.restart_unit(unit)
        settled = _await_state(
            port=port if port is not None else s.port, host=host or s.host, cfg=cfg
        )
        if settled.running:
            return settled
        raise SupervisorError(
            f"The {unit.title} login item did not come back up. See {_log_path(cfg)}."
        )

    previous = _read_state(cfg)
    stop(cfg=cfg)
    return start(
        host=host or (previous.host if previous else None),
        port=port if port is not None else (previous.port if previous else None),
        log_level=log_level,
        cfg=cfg,
    )


def restartable(cfg: Settings | None = None) -> tuple[bool, str]:
    """Whether *this* instance can restart itself, and why not when it can't.

    Only a supervised instance can: :func:`restart` works by reading
    ``runtime.json`` to find and stop the running process, and a stack started
    with ``uv run precursor --dev`` publishes no such state (it is owned by the
    terminal it runs in, and Vite alongside it). Saying so is more useful than a
    button that silently does nothing.

    Deliberately **read-only**, unlike :func:`status`, which deletes the state
    file when it judges the recorded pid dead. This is a capability probe served
    from a polled HTTP endpoint, and a probe must not evict a running instance's
    own bookkeeping — a single misread would leave a live server reporting "not
    running" to `service status` and the tray.
    """
    state = _read_state(cfg)
    if state is None or not _pid_alive(state.pid):
        return False, (
            "This instance isn't supervised, so it can't restart itself — "
            "restart it the way you started it."
        )
    return True, "ready"


def request_detached_restart(cfg: Settings | None = None) -> None:
    """Restart this instance from a **detached** child process.

    The child is about to stop the very process spawning it, so it must not be
    in our process group or die with us — hence :func:`winproc.spawn_detached`
    and fully redirected stdio. ``-m precursor.backend`` rather than the console
    script, for the same reason :func:`_child_command` uses it: the running
    interpreter is guaranteed to have the package importable.
    """
    ok, detail = restartable(cfg)
    if not ok:
        raise SupervisorError(detail)
    winproc.spawn_detached(
        [
            winproc.console_interpreter(),
            "-m",
            "precursor.backend",
            *_instance_args(cfg),
            "service",
            "restart",
        ],
        cwd=str(working_dir(cfg)),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def run_foreground(
    *,
    host: str | None = None,
    port: int | None = None,
    log_level: str | None = None,
) -> None:
    """Run the app in *this* process while still publishing runtime state.

    This is what a launchd agent or systemd unit executes: those supervisors
    want to own the process themselves, but the tray and ``service status``
    still need to know where the instance landed — so we record the same state
    file a detached start would, keyed to our own pid.
    """
    from precursor.backend.services.satellite_node.service import run_if_satellite

    if run_if_satellite(host=host, port=port, log_level=log_level):
        return  # a satellite instance: its link and local UI, not the app (ADR-0003)
    # Imported lazily: __main__ imports uvicorn and owns the banner, and it
    # imports nothing from here, so this keeps the dependency one-directional.
    from precursor import __version__
    from precursor.backend.__main__ import _loopback, _resolve_port, _run_prod
    from precursor.backend.logging_config import configure_logging

    # Before anything worth reporting. A login item runs this function directly,
    # so without it the checks below would log through `logging.lastResort` —
    # which drops INFO entirely and sends the rest, unformatted, to a stderr the
    # service manager owns.
    #
    # Console only: `_run_prod` opens the rotating file once this process has
    # committed to *being* the instance. Opening it here would give the file two
    # writers in the one case that matters — the branch below, where an instance
    # is already running and already holds it.
    configure_logging(get_settings().log_level)

    # A login item and a manual `service start` can both fire — on install, the
    # launchd/systemd unit starts at load while the user may already have one
    # running. Binding regardless would hit --strict-port and exit non-zero,
    # which KeepAlive reads as a crash and retries forever. Exiting *successfully*
    # says "already served, nothing to do" and ends the loop.
    current = status()
    if current.running and current.state is not None:
        logger.info(
            "Precursor is already running on %s (pid %s) — nothing to do.",
            current.state.url,
            current.state.pid,
        )
        return

    # Become the process the detached path would have spawned: Popen gives that
    # child ``cwd=working_dir()``, and settings (``.env``, and a checkout's
    # relative database URL) resolve against the working directory — so adopt it
    # here too, then re-read settings so both paths land on identical values.
    os.chdir(working_dir())
    get_settings.cache_clear()
    cfg = get_settings()
    from precursor.backend.instances import data_dir_in_use

    if data_dir_in_use(cfg.data_dir):
        # Run in a terminal, so it recorded no state: the app would refuse to
        # start over its claim, and a non-zero exit is a KeepAlive crash loop.
        logger.info(
            "Precursor already runs on %s outside the service — nothing to do.", cfg.data_dir
        )
        return
    host = host or cfg.host
    log_level = log_level or cfg.log_level
    # Strict only for an explicit ``--port``: that is somebody watching a
    # terminal, and exiting non-zero is how they learn the port was wrong. The
    # login item passes no port, and for *it* a refusal is a crash loop —
    # KeepAlive/Restart retrying forever against a port someone else owns. It
    # would rather run somewhere and say so: `runtime.json` publishes the real
    # URL, which is what `service status` and the tray read anyway.
    preferred = port if port is not None else cfg.port
    from precursor.backend.supervisor_ports import other_instances_ports

    avoid = frozenset(other_instances_ports())
    resolved = _resolve_port(host, preferred, strict=port is not None, avoid=avoid)
    if resolved != preferred:
        logger.warning(
            "Port %s is in use — Precursor is starting on %s instead.", preferred, resolved
        )
    connect_host = _loopback(host)

    _write_state(
        RuntimeState(
            pid=os.getpid(),
            host=host,
            port=resolved,
            url=f"http://{connect_host}:{resolved}/",
            version=__version__,
            started_at=utcnow().isoformat(),
            log_file=str(_log_path()),
        )
    )
    try:
        _run_prod(host, resolved, log_level, strict_port=True, open_browser=False)
    finally:
        # Only if the record is still ours. A losing process must not delete
        # the state of a different, healthy instance.
        _clear_state(only_if_pid=os.getpid())

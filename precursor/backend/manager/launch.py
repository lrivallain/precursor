"""Opening Precursor Manager from the tray: its own process, watched briefly.

Its own process because pystray and pywebview both want the main thread on
macOS. Spawned from the running interpreter, never a ``precursor`` found on
PATH (which may be another install). A window that fails to come up (no web
view backend, say) would otherwise fail silently: its stderr goes to a file,
and an early exit is reported with that file's last line.
"""

from __future__ import annotations

import logging
import subprocess
import sys
import threading
from collections.abc import Callable
from pathlib import Path

from precursor.backend import autostart, instances, supervisor, winproc
from precursor.backend.logging_config import log_path
from precursor.backend.manager import window

logger = logging.getLogger(__name__)

Notify = Callable[[str, str], None]

FAILED = "Could not open Precursor Manager"
ERROR_LOG = "manager.err.log"
# An exit within this long is the window failing to open, not the user closing it.
_WATCH_SECONDS = 3.0
# Never registered as a login item: only its Windows argv is reused.
_UNIT = autostart.Unit(key="manager", title="Precursor Manager", args=("manager",))


def command() -> list[str]:
    """``precursor manager`` with the running interpreter.

    On Windows its ``pythonw`` (no console window), as a login item runs it.
    """
    if sys.platform == "win32":
        return autostart.windows_command(_UNIT)
    return [sys.executable, "-m", "precursor.backend", "manager"]


def error_log() -> Path:
    """In the ``default`` instance's log folder, beside the tray's own log."""
    default = instances.default_instance()
    try:
        return log_path(ERROR_LOG, cfg=default.settings())
    except instances.InstanceError:
        # Its `.env` is unreadable: where its logs go when it has none.
        return Path(default.data_dir) / "logs" / ERROR_LOG


def spawn(notify: Notify) -> None:
    """Start the manager's process, or say why it can't be."""
    if not window.available():
        notify("Precursor Manager is not installed", window.missing_deps_message())
        return
    if window.page() is None:
        notify("Precursor Manager is not built", window.missing_page_message())
        return
    err = error_log()
    try:
        err.parent.mkdir(parents=True, exist_ok=True)
        # Truncated per launch: its last line is about this one.
        with err.open("wb") as stderr:
            child = subprocess.Popen(
                command(),
                # Not the tray's: `-m` puts the working directory first on
                # sys.path, and a Precursor checkout there would be imported.
                cwd=str(err.parent),
                env=supervisor.child_env(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=stderr,
                **winproc.detached(),
            )
    except OSError as exc:
        logger.error("%s: %s", FAILED, exc)
        notify(FAILED, str(exc))
        return
    _in_background(lambda: _report_early_exit(child, err, notify))


def _in_background(target: Callable[[], None]) -> None:
    threading.Thread(target=target, name="manager-watch", daemon=True).start()


def _report_early_exit(child: subprocess.Popen[bytes], err: Path, notify: Notify) -> None:
    try:
        code = child.wait(timeout=_WATCH_SECONDS)
    except subprocess.TimeoutExpired:
        # Open: reaped when the window closes.
        child.wait()
        return
    if code != 0:
        reason = _last_line(err) or f"it exited with code {code}"
        logger.error("%s: %s", FAILED, reason)
        notify(FAILED, reason)


def _last_line(path: Path) -> str:
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return ""
    return next((line.strip() for line in reversed(lines) if line.strip()), "")

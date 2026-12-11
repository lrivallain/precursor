"""The tray's side of the quick prompt: the global shortcut and a window kept warm.

The tray is the one long-lived process, so it registers the shortcut (from
the settings Precursor Manager saves, re-read on every poll) and keeps
``precursor quick --resident`` running hidden: a pywebview window takes about a
second to start, too long for a shortcut. Pressing the shortcut writes ``show``
to that process's stdin; each prompt it sends comes back as a JSON line on its
stdout, which becomes a notification. What became of the registration is
saved for the Manager to show (``prefs.save_status``).
"""

from __future__ import annotations

import contextlib
import json
import logging
import subprocess
import sys
import threading
import webbrowser
from collections.abc import Callable
from typing import IO, Any

from precursor.backend import supervisor, winproc
from precursor.backend.manager import launch
from precursor.backend.manager import window as manager_window
from precursor.backend.quick import hotkey, prefs, shortcut
from precursor.backend.quick import window as quick_window

logger = logging.getLogger(__name__)

Notify = Callable[[str, str], None]
OnUiThread = Callable[[Callable[[], None]], None]

FAILED = "Could not open the quick prompt"
ERROR_LOG = "quick.err.log"
_ASFW_ANY = 0xFFFFFFFF  # AllowSetForegroundWindow: any process


class QuickPromptHook:
    def __init__(self, notify: Notify, on_ui_thread: OnUiThread) -> None:
        self._notify = notify
        self._on_ui_thread = on_ui_thread
        self._lock = threading.Lock()
        self._child: subprocess.Popen[bytes] | None = None
        self._registration: hotkey.Registration | None = None
        # (enabled, shortcut) last applied; None before the first refresh, and
        # after a refusal, so the next poll tries again (the app holding the
        # keys may have quit).
        self._applied: tuple[bool, str] | None = None
        self._last_error: str | None = None
        self._stopping = False

    # --- the shortcut -------------------------------------------------------

    def refresh(self) -> None:
        """Apply the saved settings when they changed (called on every poll)."""
        saved = prefs.load()
        wanted = (saved.enabled, saved.shortcut)
        if wanted == self._applied or self._stopping:
            return
        self._applied = wanted
        self._on_ui_thread(lambda: self._apply(*wanted))

    def label(self) -> str:
        """The shortcut as the OS writes it, while it is registered."""
        if self._registration is None or self._applied is None:
            return ""
        return shortcut.parse(self._applied[1]).label(sys.platform)

    def _apply(self, enabled: bool, spec: str) -> None:
        self._unregister()
        if not enabled:
            prefs.clear_status()
            return
        try:
            self._registration = hotkey.register(shortcut.parse(spec), self.show)
        except hotkey.HotkeyError as exc:
            if str(exc) != self._last_error:
                logger.warning("Quick prompt shortcut %s not registered: %s", spec, exc)
            self._last_error = str(exc)
            self._applied = None
            prefs.save_status(prefs.Status(spec, str(exc)))
            return
        self._last_error = None
        prefs.save_status(prefs.Status(spec, None))
        # Warm the window now, so the first press shows it at once.
        threading.Thread(target=self._ensure_quietly, name="quick-warm", daemon=True).start()

    def _unregister(self) -> None:
        registration, self._registration = self._registration, None
        if registration is not None:
            registration.unregister()

    # --- the window -----------------------------------------------------------

    def show(self) -> None:
        """Show the bar; off the caller's thread (the shortcut's, or the menu's)."""
        threading.Thread(target=self._show, name="quick-show", daemon=True).start()

    def _show(self) -> None:
        with self._lock:
            for _attempt in range(2):
                child = self._ensure()
                if child is None:
                    return
                _allow_foreground()
                try:
                    assert child.stdin is not None
                    child.stdin.write(f"{quick_window.SHOW}\n".encode())
                    child.stdin.flush()
                    return
                except OSError:
                    # It died since: start a fresh one and try once more.
                    self._child = None

    def _ensure_quietly(self) -> None:
        with self._lock:
            self._ensure()

    def _ensure(self) -> subprocess.Popen[bytes] | None:
        """The running window process, started when there is none. Hold the lock."""
        if self._child is not None and self._child.poll() is None:
            return self._child
        if not manager_window.available():
            self._notify("The quick prompt is not installed", manager_window.missing_deps_message())
            return None
        err = launch.error_log(ERROR_LOG)
        try:
            err.parent.mkdir(parents=True, exist_ok=True)
            with err.open("wb") as stderr:
                child = subprocess.Popen(
                    launch.command("quick", "--resident"),
                    cwd=str(err.parent),
                    env=supervisor.child_env(),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=stderr,
                    **winproc.detached(),
                )
        except OSError as exc:
            logger.error("%s: %s", FAILED, exc)
            self._notify(FAILED, str(exc))
            return None
        self._child = child
        threading.Thread(
            target=self._read_events, args=(child,), name="quick-events", daemon=True
        ).start()
        return child

    def _read_events(self, child: subprocess.Popen[bytes]) -> None:
        assert child.stdout is not None
        for raw in _lines(child.stdout):
            self._on_event(raw)
        code = child.wait()
        if code != 0 and not self._stopping:
            reason = launch.last_line(launch.error_log(ERROR_LOG)) or f"it exited with code {code}"
            logger.error("%s: %s", FAILED, reason)
            self._notify(FAILED, reason)

    def _on_event(self, raw: bytes) -> None:
        try:
            event = json.loads(raw)
        except ValueError:
            return
        if not isinstance(event, dict) or event.get("event") != "sent":
            return
        self._notify(*sent_notification(event))
        url = event.get("url")
        if event.get("open") and isinstance(url, str) and url.startswith(("http://", "https://")):
            webbrowser.open(url)

    def stop(self) -> None:
        """At the tray's exit: drop the shortcut, and let the window process end."""
        self._stopping = True
        with contextlib.suppress(Exception):
            self._unregister()
        prefs.clear_status()
        child, self._child = self._child, None
        if child is not None and child.stdin is not None:
            with contextlib.suppress(OSError):
                child.stdin.close()


def sent_notification(event: dict[str, Any]) -> tuple[str, str]:
    """The notification's title and message for a prompt the bar sent."""
    # "New", not "started": a chat waits in the queue while too many run.
    what = "New agent" if event.get("kind") == "agent" else "New chat"
    return f"{what} on {event.get('instance') or 'Precursor'}", str(event.get("title") or "")


def _allow_foreground() -> None:
    """Windows: let the window process take the focus.

    The tray got the key press, so only it may bring a window to the front;
    without this the bar shows on top but the keys go on to the previous app.
    Any process (ASFW_ANY), not the child's pid: in a venv that pid is the
    launcher, whose own child owns the window.
    """
    if sys.platform != "win32":
        return
    import ctypes

    with contextlib.suppress(Exception):
        ctypes.WinDLL("user32").AllowSetForegroundWindow(_ASFW_ANY)


def _lines(stream: IO[bytes]) -> Any:
    return iter(stream.readline, b"")

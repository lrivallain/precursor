"""Bringing the Copilot CLI client up, and recovering when it won't come up.

The capability probe (:func:`runtime.agents_available`) only checks that a CLI
binary exists, so "available" can still mean "won't start": the usual case is
an SDK upgrade whose pinned CLI isn't cached yet, which makes the probe fall
back to a ``copilot`` on ``PATH`` that speaks an older protocol, or that is
only a launcher with no CLI behind it. This module
keeps the real start error for the UI and the turn errors, tells Settings when
installing the SDK's own CLI would fix it, and lets the manager retry a failed
start later instead of staying down until the app restarts.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from typing import TYPE_CHECKING, Literal

from precursor.backend.services.agents import runtime

if TYPE_CHECKING:
    from precursor.backend.services.agents.manager import AgentManager

logger = logging.getLogger(__name__)

# Cap how long we wait for the out-of-process runtime to come up so a stuck or
# unauthenticated CLI can't block app startup or a settings save indefinitely.
START_TIMEOUT_SECONDS = 30.0
# A failed start is retried on demand (a turn, a workflow step) at most this
# often, so a runtime that can't start doesn't spawn a CLI per request.
RETRY_INTERVAL_SECONDS = 60.0


def is_protocol_mismatch(exc: BaseException) -> bool:
    """Whether the CLI and the SDK disagree on their protocol version."""
    return "protocol version mismatch" in str(exc).lower()


def is_cli_missing(exc: BaseException) -> bool:
    """Whether what was started is a launcher that found no Copilot CLI to run.

    VS Code's ``copilot`` launcher prints "GitHub Copilot CLI was not found"
    and exits with 127, the shell's "command not found" code (#690).
    """
    text = str(exc).lower()
    return "copilot cli was not found" in text or "exited with code 127" in text


# A start failure whose cause is known and has a fix to offer.
Cause = Literal["outdated", "missing"]


def cause_of(exc: BaseException) -> Cause | None:
    if is_protocol_mismatch(exc):
        return "outdated"
    if is_cli_missing(exc):
        return "missing"
    return None


# What Settings → Agents fixes by installing the SDK's own CLI.
_INSTALL_HINTS: dict[Cause, str] = {
    "outdated": "the Copilot CLI is older than the SDK expects ({error}); "
    "install the Copilot CLI from Settings → Agents",
    "missing": "the Copilot CLI is not installed ({error}); "
    "install the Copilot CLI from Settings → Agents",
}
# What only changing ``COPILOT_CLI_PATH`` fixes: it wins over the SDK's cache.
_OVERRIDE_HINTS: dict[Cause, str] = {
    "outdated": "the Copilot CLI that COPILOT_CLI_PATH points at is older than the SDK "
    "expects ({error}); update it or unset COPILOT_CLI_PATH",
    "missing": "COPILOT_CLI_PATH doesn't point at the Copilot CLI ({error}); "
    "point it at the CLI or unset COPILOT_CLI_PATH",
}


def describe(exc: BaseException) -> str:
    text = str(exc).strip()
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


class RuntimeStarter:
    """Starts the manager's SDK client and remembers why it last failed."""

    def __init__(self, manager: AgentManager) -> None:
        self._manager = manager
        self.error: str | None = None
        self._cause: Cause | None = None
        self._next_retry = 0.0
        # Held across the cooldown check *and* the start, so turns that arrive
        # together while the runtime is down spawn one CLI, not one each.
        self._retry_lock = asyncio.Lock()

    async def start_client(self) -> bool:
        """Spawn the CLI and connect; ``False`` (with :attr:`error` set) if it won't."""
        try:
            await self._spawn()
        except Exception as exc:
            self.error = describe(exc)
            self._cause = cause_of(exc)
            self._next_retry = time.monotonic() + RETRY_INTERVAL_SECONDS
            if self._hint():
                # Explained in Settings with its fix; a traceback on every boot
                # and retry would only add an error report each time. A known
                # cause with no fix to offer (the SDK's own CLI failing) still
                # gets one: that is a real incompatibility worth reporting.
                logger.warning("Failed to start Copilot SDK client: %s", self.error)
            else:
                logger.error("Failed to start Copilot SDK client", exc_info=exc)
            return False
        self.error = None
        self._cause = None
        return True

    def _install_fixes(self, cause: Cause) -> bool:
        """The start failed for ``cause`` and installing the SDK's own CLI fixes it.

        Once cached, the probe prefers it over a ``PATH`` install. Never
        downloaded unasked: it's ~100 MB. Not when ``COPILOT_CLI_PATH`` pins the
        binary: that wins over the cache, so only changing the override helps.
        """
        return (
            self._cause == cause
            and runtime.cli_path_override() is None
            and runtime.sdk_cached_cli_path() is None
        )

    @property
    def cli_outdated(self) -> bool:
        """The CLI in use speaks another protocol and the SDK's own isn't cached."""
        return self._install_fixes("outdated")

    @property
    def cli_missing(self) -> bool:
        """The ``copilot`` started found no CLI to run and the SDK's own isn't cached."""
        return self._install_fixes("missing")

    async def retry_start(self) -> None:
        """Try :meth:`AgentManager.start` again, once the interval after a failure has passed."""
        async with self._retry_lock:
            if time.monotonic() < self._next_retry:
                return
            await self._manager.start()

    def _hint(self) -> str | None:
        """The last start failure with the fix to offer, when its cause has one."""
        if self._cause is None:
            return None
        if runtime.cli_path_override() is not None:
            return _OVERRIDE_HINTS[self._cause].format(error=self.error)
        if self._install_fixes(self._cause):
            return _INSTALL_HINTS[self._cause].format(error=self.error)
        return None

    def unavailable_detail(self) -> str:
        hint = self._hint()
        if hint:
            return hint
        if self.error:
            return f"the Copilot CLI failed to start ({self.error})"
        _ok, detail = runtime.agents_available()
        return detail

    async def _spawn(self) -> None:
        m = self._manager
        try:
            sdk = runtime.load_sdk()
            m._client = runtime.build_client(sdk)
            await asyncio.wait_for(m._client.start(), timeout=START_TIMEOUT_SECONDS)
        except Exception:
            with contextlib.suppress(Exception):
                if m._client is not None:
                    await m._client.stop()
            m._client = None
            raise

"""Bringing the Copilot CLI client up, and recovering when it won't come up.

The capability probe (:func:`runtime.agents_available`) only checks that a CLI
binary exists, so "available" can still mean "won't start": the usual case is
an SDK upgrade whose pinned CLI isn't cached yet, which makes the probe fall
back to a ``copilot`` on ``PATH`` that speaks an older protocol. This module
keeps the real start error for the UI and the turn errors, tells Settings when
installing the SDK's own CLI would fix it, and lets the manager retry a failed
start later instead of staying down until the app restarts.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from typing import TYPE_CHECKING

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


def describe(exc: BaseException) -> str:
    text = str(exc).strip()
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


class RuntimeStarter:
    """Starts the manager's SDK client and remembers why it last failed."""

    def __init__(self, manager: AgentManager) -> None:
        self._manager = manager
        self.error: str | None = None
        self._outdated = False
        self._next_retry = 0.0
        # Held across the cooldown check *and* the start, so turns that arrive
        # together while the runtime is down spawn one CLI, not one each.
        self._retry_lock = asyncio.Lock()

    async def start_client(self) -> bool:
        """Spawn the CLI and connect; ``False`` (with :attr:`error` set) if it won't."""
        try:
            await self._spawn()
        except Exception as exc:
            logger.error("Failed to start Copilot SDK client", exc_info=exc)
            self.error = describe(exc)
            self._outdated = is_protocol_mismatch(exc)
            self._next_retry = time.monotonic() + RETRY_INTERVAL_SECONDS
            return False
        self.error = None
        self._outdated = False
        return True

    @property
    def cli_outdated(self) -> bool:
        """The CLI in use speaks another protocol and the SDK's own isn't cached.

        Installing it (Settings → Agents) fixes this: once cached, the probe
        prefers it over a ``PATH`` install. Never downloaded unasked: it's ~100 MB.
        Not when ``COPILOT_CLI_PATH`` pins the binary: that wins over the cache,
        so only changing the override helps (see :attr:`override_outdated`).
        """
        return (
            self._outdated
            and runtime.cli_path_override() is None
            and runtime.sdk_cached_cli_path() is None
        )

    @property
    def override_outdated(self) -> bool:
        """The CLI ``COPILOT_CLI_PATH`` pins speaks another protocol than the SDK."""
        return self._outdated and runtime.cli_path_override() is not None

    async def retry_start(self) -> None:
        """Try :meth:`AgentManager.start` again, once the interval after a failure has passed."""
        async with self._retry_lock:
            if time.monotonic() < self._next_retry:
                return
            await self._manager.start()

    def unavailable_detail(self) -> str:
        if self.cli_outdated:
            return (
                f"the Copilot CLI is older than the SDK expects ({self.error}); "
                "install the Copilot CLI from Settings → Agents"
            )
        if self.override_outdated:
            return (
                f"the Copilot CLI that COPILOT_CLI_PATH points at is older than the SDK "
                f"expects ({self.error}); update it or unset COPILOT_CLI_PATH"
            )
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

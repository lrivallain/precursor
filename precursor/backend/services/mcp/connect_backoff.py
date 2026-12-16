"""Remember that an MCP server just failed to connect, so turns stop waiting on it.

A turn waits for every enabled server to connect. Without a memory of the last
failure, a server that hangs for 20 s before closing costs 20 s on *every*
turn. Each ``MCPServerEntry`` carries one ``ConnectBackoff``: a failed connect
records the error and a retry time (30 s, doubling up to 10 min), a successful
one clears it. While it stands, ``MCPClientManager.acquire`` reports the server
unavailable at once and retries it in the background, off the turn's path.

A server needing an interactive sign-in is not recorded here; it has its own
short-circuit (``MCPClientManager.mark_auth_required``).
"""

from __future__ import annotations

import time
from dataclasses import dataclass

FIRST_WINDOW_SECONDS = 30.0
MAX_WINDOW_SECONDS = 600.0


@dataclass(slots=True)
class ConnectBackoff:
    """The last connect failure of one server, and when to try it again."""

    error: str | None = None
    failures: int = 0
    retry_at: float = 0.0
    # The GitHub token the failed connect used: another one is worth a try now.
    token: str = ""

    @property
    def failing(self) -> bool:
        return self.error is not None

    def record_failure(self, error: str, *, token: str = "", now: float | None = None) -> None:
        self.failures += 1
        doublings = min(self.failures - 1, 8)
        window = min(FIRST_WINDOW_SECONDS * 2**doublings, MAX_WINDOW_SECONDS)
        self.retry_at = (time.monotonic() if now is None else now) + window
        self.error = error or "connection failed"
        self.token = token

    def clear(self) -> None:
        self.error = None
        self.failures = 0
        self.retry_at = 0.0
        self.token = ""

    def due(self, *, now: float | None = None) -> bool:
        """Whether a failing server's window has passed, so it is worth a retry."""
        return self.failing and (time.monotonic() if now is None else now) >= self.retry_at

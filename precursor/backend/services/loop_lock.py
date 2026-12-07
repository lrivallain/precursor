"""An ``asyncio.Lock`` that is safe to keep in a module or a singleton.

A plain ``asyncio.Lock`` binds to the first event loop that has to wait for
it, and raises "bound to a different event loop" when another loop does the
same later. The app runs one loop, but the tests run many (pytest-asyncio's,
and one per ``TestClient``), so a process-wide lock made with
``asyncio.Lock()`` fails the next time two callers contend for it. This one
keeps a lock per running loop: in the app it behaves exactly like one lock.
"""

from __future__ import annotations

import asyncio
import threading
from types import TracebackType


class LoopLock:
    """``async with`` it like an ``asyncio.Lock``; each event loop gets its own."""

    def __init__(self) -> None:
        # Not a WeakKeyDictionary: a contended lock holds its loop strongly, so
        # the key would never die. Closed loops are dropped on the next use.
        self._locks: dict[asyncio.AbstractEventLoop, asyncio.Lock] = {}
        # A TestClient runs its loop in another thread, so two loops can reach
        # the cache at once; this guards the lookup, pruning and insertion.
        self._guard = threading.Lock()

    def current(self) -> asyncio.Lock:
        """The running loop's lock, created on first use."""
        loop = asyncio.get_running_loop()
        with self._guard:
            lock = self._locks.get(loop)
            if lock is None:
                for old in [old for old in self._locks if old.is_closed()]:
                    del self._locks[old]
                lock = self._locks[loop] = asyncio.Lock()
            return lock

    async def __aenter__(self) -> None:
        await self.current().acquire()

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        self.current().release()

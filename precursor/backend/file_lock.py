"""Advisory locks on an open file, across processes (flock / msvcrt).

The OS drops the lock when the process dies, however it dies, so a held lock
is a reliable "someone is alive here" signal that a pid file is not.
"""

from __future__ import annotations

import contextlib
import importlib
import os
import time
from collections.abc import Iterator
from pathlib import Path
from typing import IO, Any


def _msvcrt() -> Any:  # pragma: no cover - Windows-only path
    # Typed as Any: mypy on macOS/Linux has no msvcrt stubs.
    return importlib.import_module("msvcrt")


def lock(handle: IO[bytes], *, blocking: bool = True) -> bool:
    """Take an exclusive lock on ``handle``; ``False`` if held and not ``blocking``."""
    if os.name == "nt":  # pragma: no cover - Windows-only path
        msvcrt = _msvcrt()
        # Polled rather than LK_LOCK, which gives up with EDEADLOCK after ten
        # one-second retries: a busy lock must wait, not fail.
        while True:
            handle.seek(0)
            try:
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError:
                if not blocking:
                    return False
                time.sleep(0.05)
            else:
                return True
    import fcntl

    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
    except BlockingIOError:
        return False
    return True


def unlock(handle: IO[bytes]) -> None:
    if os.name == "nt":  # pragma: no cover - Windows-only path
        msvcrt = _msvcrt()
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        return
    import fcntl

    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


@contextlib.contextmanager
def held(path: Path, *, blocking: bool = True) -> Iterator[bool]:
    """Hold an exclusive lock on the file at ``path`` (created) for the block.

    Yields whether it is held: ``False`` only when not ``blocking`` and taken.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        if not lock(handle, blocking=blocking):
            yield False
            return
        try:
            yield True
        finally:
            unlock(handle)

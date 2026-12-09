"""Advisory locks on an open file, across processes (flock / msvcrt).

The OS drops the lock when the process dies, however it dies, so a held lock
is a reliable "someone is alive here" signal that a pid file is not.
"""

from __future__ import annotations

import contextlib
import importlib
import os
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
        handle.seek(0)
        try:
            msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK if blocking else msvcrt.LK_NBLCK, 1)
        except OSError:
            if blocking:
                raise
            return False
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
def held(path: Path) -> Iterator[None]:
    """Hold an exclusive lock on the file at ``path`` (created) for the block."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as handle:
        lock(handle)
        try:
            yield
        finally:
            unlock(handle)

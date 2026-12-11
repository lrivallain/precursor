"""Hand a path to the desktop's file manager (or its default application).

Small and platform-shaped on purpose: "show me where that lives" is a question
the background app answers twice — once from Precursor Manager, once from
``precursor service data-dir --reveal`` — and neither should carry its own copy
of the platform quirks. :func:`open_file` is the same hand-off for a *file*
rather than a directory, which is how Precursor Manager opens an instance log.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import sys
from pathlib import Path

logger = logging.getLogger(__name__)


class RevealError(RuntimeError):
    """The path could not be shown in a file manager."""


def _opener() -> list[str] | None:
    if sys.platform == "darwin":
        return ["open"]
    if os.name == "nt":  # pragma: no cover - Windows-only path
        return ["explorer"]
    # Freedesktop systems: xdg-open dispatches to whatever file manager is
    # configured. A headless box has neither, which is a clear "not supported"
    # rather than an error worth raising.
    return ["xdg-open"] if shutil.which("xdg-open") else None


def reveal(path: Path) -> None:
    """Open ``path`` in the platform file manager, creating it if needed.

    The data directory is created lazily by whichever feature writes to it
    first, so on a fresh install it may not exist yet — and "nothing happened"
    is a worse answer than an empty folder.
    """
    try:
        path.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise RevealError(f"Could not create {path}: {exc}") from exc

    _launch(path)


def open_file(path: Path) -> None:
    """Open ``path`` with whatever the desktop registers for that file type.

    Same hand-off as :func:`reveal`, minus the "create it" step: a log file that
    doesn't exist yet is a fact worth reporting, not something to conjure — an
    empty window would only look like the app logs nothing.
    """
    if not path.is_file():
        raise RevealError(f"There is no file at {path} yet.")
    _launch(path)


def edit_text(path: Path, *, create_with: str | None = None) -> None:
    """Open the text file ``path`` in a text editor.

    Not :func:`open_file`: a ``.env`` has no registered application on macOS
    or Windows, so "open with the default app" fails or asks. A missing file
    is created holding ``create_with`` (a comment saying what goes there)
    when given; otherwise it is reported.
    """
    if not path.is_file():
        if create_with is None:
            raise RevealError(f"There is no file at {path} yet.")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(create_with, encoding="utf-8")
        except OSError as exc:
            raise RevealError(f"Could not create {path}: {exc}") from exc
    if sys.platform == "darwin":
        _launch(path, ["open", "-t"])
    elif os.name == "nt":
        # Not waited on: Notepad, unlike `open` and `xdg-open`, runs until closed.
        try:
            subprocess.Popen(["notepad.exe", str(path)])
        except OSError as exc:
            raise RevealError(f"Could not open {path}: {exc}") from exc
    else:
        _launch(path)


def _launch(path: Path, opener: list[str] | None = None) -> None:
    opener = opener or _opener()
    if opener is None:
        raise RevealError(
            f"No file manager integration is available on {sys.platform}. The path is: {path}"
        )

    try:
        result = subprocess.run(
            [*opener, str(path)],
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RevealError(f"Could not open {path}: {exc}") from exc

    # Explorer reports failure (exit 1) even when it opened the window, so its
    # exit code says nothing and checking it would break the common case.
    if result.returncode != 0 and os.name != "nt":
        raise RevealError(
            f"`{opener[0]}` failed for {path}: "
            f"{result.stderr.strip() or f'exit {result.returncode}'}"
        )

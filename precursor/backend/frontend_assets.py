"""Where the built web assets are: the SPA (and its manager page) and the docs.

Shared by the app, which serves them, and ``precursor manager``, which opens
the manager page in a native window without any server of the app's.
"""

from __future__ import annotations

import os
from importlib.resources import as_file, files
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[2]


def _built(wheel_dir: str, checkout_dir: Path) -> Path | None:
    """``precursor/<wheel_dir>`` in an installed wheel, else ``checkout_dir``."""
    try:
        resource = files("precursor").joinpath(wheel_dir)
        with as_file(resource) as path:
            if path.is_dir():
                return path
    except (ModuleNotFoundError, FileNotFoundError):
        pass
    return checkout_dir if checkout_dir.is_dir() else None


def frontend_dist_dir() -> Path | None:
    """Locate the built SPA assets.

    Looks first inside the installed wheel (``precursor/frontend_dist``), then
    falls back to the source tree (``frontend/dist``) so ``uvicorn`` works
    from a checkout without ``pip install``.
    """
    return _built("frontend_dist", _REPO_ROOT / "frontend" / "dist")


def website_dist_dir() -> Path | None:
    """Locate the built VitePress docs, expected to be built with base ``/docs/``.

    An installed wheel bundles the site as ``precursor/website_dist``; a source
    checkout falls back to VitePress's default output at
    ``website/.vitepress/dist``. Returns ``None`` when the docs have not been
    built (``precursor --dev`` serves them via a live VitePress server instead,
    so this static path is unused there).
    """
    return _built("website_dist", _REPO_ROOT / "website" / ".vitepress" / "dist")


def frontend_is_stale(frontend_dir: Path, dist_dir: Path) -> bool:
    """Return True if the built SPA bundle is missing or out of date.

    The bundle is stale when ``dist_dir`` or its ``index.html`` entry point is
    absent, or when any frontend *source* input is newer than the newest file in
    ``dist_dir``. Source inputs are everything under ``frontend/`` except the
    ``node_modules/`` and ``dist/`` trees (dependencies and build outputs, which
    say nothing about whether the app code changed).
    """
    if not dist_dir.is_dir() or not (dist_dir / "index.html").is_file():
        return True

    def _newest_mtime(root: Path, *, skip: frozenset[str] = frozenset()) -> float:
        newest = 0.0
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d not in skip]
            for name in filenames:
                try:
                    mtime = os.stat(os.path.join(dirpath, name)).st_mtime
                except OSError:  # pragma: no cover - file vanished mid-walk
                    continue
                if mtime > newest:
                    newest = mtime
        return newest

    newest_source = _newest_mtime(frontend_dir, skip=frozenset({"node_modules", "dist"}))
    newest_dist = _newest_mtime(dist_dir)
    return newest_source > newest_dist

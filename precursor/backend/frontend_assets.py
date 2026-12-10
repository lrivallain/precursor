"""Where the built web assets are: the SPA (and its manager page) and the docs.

Shared by the app, which serves them, and ``precursor manager``, which opens
the manager page in a native window without any server of the app's.
"""

from __future__ import annotations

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

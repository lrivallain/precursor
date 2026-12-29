"""Read one value from a ``.env`` the way the settings read it.

Stdlib + python-dotenv only: ``instances`` reads instances' ``.env`` files
before any settings load.
"""

from __future__ import annotations

from pathlib import Path

from dotenv import dotenv_values

PORT_ENV_VAR = "PRECURSOR_PORT"


def env_file_value(path: Path, name: str, *, keep_empty: bool = False) -> str | None:
    """``name``'s value in a ``.env``, parsed as the settings parse it.

    Same parser as pydantic-settings (python-dotenv: ``export``, quotes, inline
    comments, last assignment wins) and case-insensitive like ``Settings``.
    An empty value reads as unset, unless ``keep_empty`` (where ``""`` means
    something, like ``PRECURSOR_UPDATE_CHANNEL=``).
    """
    if not path.is_file():
        return None
    try:
        values = dotenv_values(path, encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    found = None
    for key, value in values.items():
        if key.upper() == name and (value or (keep_empty and value is not None)):
            found = value.strip()
    return found if keep_empty else (found or None)


def as_port(raw: str | None) -> int | None:
    try:
        return int(raw) if raw is not None else None
    except ValueError:
        return None


def env_file_port(path: Path) -> int | None:
    """The port assigned by an uncommented ``PRECURSOR_PORT`` line, if any."""
    return as_port(env_file_value(path, PORT_ENV_VAR))

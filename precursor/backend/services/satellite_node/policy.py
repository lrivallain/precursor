"""What a satellite shares with its gateway, in ``policy.json`` in its data dir.

The satellite enforces it whatever the gateway asks (ADR-0003, decision 6):
only folders listed as roots are reachable; writing and running commands are
off unless a root turns them on. Re-read on every call, so an edit applies
without a restart. Parsed strictly: an unknown key is an error rather than a
setting silently ignored.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError

FILENAME = "policy.json"
_MAX_PATH = 4096
_LIMITS = {
    "command_timeout_seconds": (120, 1, 3600),
    "max_read_bytes": (1_000_000, 1_000, 5_000_000),
    "max_write_bytes": (1_000_000, 1_000, 5_000_000),
}
TEMPLATE = {
    "roots": [],
    "command_timeout_seconds": 120,
    "max_read_bytes": 1_000_000,
    "max_write_bytes": 1_000_000,
}


class PolicyError(ToolError, ValueError):
    """A policy file that can't be used, or a request the policy refuses.

    A ``ToolError``: the MCP server shows its message to the model, where any
    other exception reads as a bare "Error executing tool".
    """


@dataclass(frozen=True)
class Root:
    path: Path  # resolved: symlinks followed
    write: bool = False
    commands: bool = False
    # On a case-insensitive filesystem (macOS by default, Windows), "SECRET" is
    # the "secret" folder: compared case-sensitively, a read-only folder nested
    # in a writable root could be written through another spelling.
    folds_case: bool = False

    def holds(self, target: Path) -> bool:
        if self.folds_case:
            mine = tuple(part.casefold() for part in self.path.parts)
            theirs = tuple(part.casefold() for part in target.parts)
        else:
            mine, theirs = self.path.parts, target.parts
        return theirs[: len(mine)] == mine


def folds_case(path: Path) -> bool:
    """Whether ``path``'s filesystem ignores case: the same folder answers in another case."""
    other = Path(str(path).swapcase())
    if str(other) == str(path):
        return False  # no letters to tell by
    try:
        return os.path.samefile(path, other)
    except OSError:
        return False


@dataclass(frozen=True)
class Policy:
    roots: tuple[Root, ...] = ()
    command_timeout_seconds: int = 120
    max_read_bytes: int = 1_000_000
    max_write_bytes: int = 1_000_000

    def summary(self) -> dict[str, Any]:
        """What the gateway is told in ``hello``, and the model by ``list_roots``."""
        return {
            "roots": [
                {"path": str(r.path), "write": r.write, "commands": r.commands} for r in self.roots
            ]
        }


def path_in(data_dir: str | Path) -> Path:
    return Path(data_dir) / FILENAME


def _flag(item: dict[str, Any], key: str) -> bool:
    value = item.get(key, False)
    if not isinstance(value, bool):
        raise PolicyError(f"Root {item.get('path')!r}: '{key}' must be true or false.")
    return value


def _root(item: object) -> Root:
    if not isinstance(item, dict):
        raise PolicyError("Each root must be an object with a 'path'.")
    unknown = set(item) - {"path", "write", "commands"}
    if unknown:
        raise PolicyError(f"Unknown root key(s): {', '.join(sorted(unknown))}.")
    raw = item.get("path")
    if not isinstance(raw, str) or not raw.strip():
        raise PolicyError("A root has no 'path'.")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise PolicyError(f"Root {raw!r} must be an absolute path.")
    if not path.is_dir():
        raise PolicyError(f"Root {raw!r} is not an existing folder.")
    resolved = path.resolve()
    return Root(
        path=resolved,
        write=_flag(item, "write"),
        commands=_flag(item, "commands"),
        folds_case=folds_case(resolved),
    )


def _limit(raw: dict[str, Any], key: str) -> int:
    default, low, high = _LIMITS[key]
    value = raw.get(key, default)
    if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
        raise PolicyError(f"'{key}' must be a whole number from {low} to {high}.")
    return value


def parse(raw: object) -> Policy:
    if not isinstance(raw, dict):
        raise PolicyError("The policy must be a JSON object.")
    unknown = set(raw) - {"roots", *_LIMITS}
    if unknown:
        raise PolicyError(f"Unknown policy key(s): {', '.join(sorted(unknown))}.")
    roots = raw.get("roots", [])
    if not isinstance(roots, list):
        raise PolicyError("'roots' must be a list.")
    return Policy(
        roots=tuple(_root(item) for item in roots),
        command_timeout_seconds=_limit(raw, "command_timeout_seconds"),
        max_read_bytes=_limit(raw, "max_read_bytes"),
        max_write_bytes=_limit(raw, "max_write_bytes"),
    )


def load(data_dir: str | Path) -> Policy:
    """The current policy; a missing file shares nothing."""
    path = path_in(data_dir)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return Policy()
    except OSError as exc:
        raise PolicyError(f"{path} can't be read: {exc}") from exc
    try:
        return parse(json.loads(text))
    except ValueError as exc:
        raise PolicyError(f"{path}: {exc}") from exc


def write_template(data_dir: str | Path) -> Path | None:
    """Create an empty policy for the user to fill in; keeps an existing one."""
    path = path_in(data_dir)
    if path.exists():
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(TEMPLATE, indent=2) + "\n", encoding="utf-8")
    return path


def locate(policy: Policy, raw: str, *, write: bool = False, commands: bool = False) -> Path:
    """The real path ``raw`` names, if the policy lets the gateway reach it.

    Symlinks are followed before the check, so a link inside a root can't lead
    out of it. The deepest matching root decides, so a read-only folder inside a
    writable one stays read-only.
    """
    if not raw or len(raw) > _MAX_PATH or "\x00" in raw:
        raise PolicyError("Invalid path.")
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise PolicyError(f"Use an absolute path inside a shared folder: {_shared(policy)}.")
    target = path.resolve()
    matches = [r for r in policy.roots if r.holds(target)]
    if not matches:
        raise PolicyError(f"{raw} is outside the shared folders: {_shared(policy)}.")
    root = max(matches, key=lambda r: len(r.path.parts))
    if write and not root.write:
        raise PolicyError(f"Writing is off for {root.path} on this satellite.")
    if commands and not root.commands:
        raise PolicyError(f"Running commands is off for {root.path} on this satellite.")
    return target


def _shared(policy: Policy) -> str:
    return ", ".join(str(r.path) for r in policy.roots) or "none (the policy shares nothing yet)"

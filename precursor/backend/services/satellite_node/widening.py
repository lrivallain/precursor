"""Whether a policy change widens what a satellite shares (ADR-0003 §16, #726).

Judged by **effective** rights, not by the edit: the deepest shared folder
decides a path's rights, so removing a read-only folder nested in a writable
one makes its contents writable, and widens. A change narrows only when no
path ends up readable, writable, open to commands or to agents that wasn't,
and no limit goes up.

Rights are constant between two root boundaries, so comparing the rights each
policy gives at every root path named by either policy covers every path.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from precursor.backend.services.satellite_node.policy import Policy, Root

LIMIT_KEYS = ("command_timeout_seconds", "max_read_bytes", "max_write_bytes")


@dataclass(frozen=True)
class Rights:
    read: bool = False
    write: bool = False
    commands: bool = False
    # An agent of the gateway may run there (#703, v3d).
    agents: bool = False

    def gains(self, before: Rights) -> bool:
        return (
            (self.read and not before.read)
            or (self.write and not before.write)
            or (self.commands and not before.commands)
            or (self.agents and not before.agents)
        )

    def as_dict(self) -> dict[str, bool]:
        return {
            "read": self.read,
            "write": self.write,
            "commands": self.commands,
            "agents": self.agents,
        }


@dataclass(frozen=True)
class PathChange:
    path: str
    before: Rights
    after: Rights


@dataclass(frozen=True)
class LimitChange:
    key: str
    before: int
    after: int


@dataclass(frozen=True)
class Change:
    paths: tuple[PathChange, ...] = ()
    limits: tuple[LimitChange, ...] = ()
    resume: bool = False
    widening: tuple[str, ...] = field(default=())

    @property
    def widens(self) -> bool:
        return bool(self.widening)

    @property
    def empty(self) -> bool:
        return not (self.paths or self.limits or self.resume)

    def as_dict(self) -> dict[str, Any]:
        """What a confirmation shows: every change, and which of them widen."""
        return {
            "paths": [
                {"path": c.path, "before": c.before.as_dict(), "after": c.after.as_dict()}
                for c in self.paths
            ],
            "limits": [{"key": c.key, "before": c.before, "after": c.after} for c in self.limits],
            "resume": self.resume,
            "widening": list(self.widening),
        }


def rights_at(policy: Policy, path: Path) -> Rights:
    """The rights the deepest shared folder holding ``path`` gives it (none: nothing)."""
    holding = [root for root in policy.roots if root.holds(path)]
    if not holding:
        return Rights()
    root = max(holding, key=lambda r: len(r.path.parts))
    return Rights(read=True, write=root.write, commands=root.commands, agents=root.agents)


def _boundaries(*policies: Policy) -> list[Root]:
    seen: dict[str, Root] = {}
    for policy in policies:
        for root in policy.roots:
            key = str(root.path).casefold() if root.folds_case else str(root.path)
            seen.setdefault(key, root)
    return sorted(seen.values(), key=lambda r: str(r.path))


def classify(current: Policy, proposed: Policy, *, resume: bool = False) -> Change:
    paths: list[PathChange] = []
    widening: list[str] = []
    for root in _boundaries(current, proposed):
        before, after = rights_at(current, root.path), rights_at(proposed, root.path)
        if before == after:
            continue
        paths.append(PathChange(str(root.path), before, after))
        if after.gains(before):
            widening.append(str(root.path))
    limits: list[LimitChange] = []
    for key in LIMIT_KEYS:
        before_value, after_value = getattr(current, key), getattr(proposed, key)
        if before_value != after_value:
            limits.append(LimitChange(key, before_value, after_value))
            if after_value > before_value:
                widening.append(key)
    if resume:
        widening.append("resume")
    return Change(paths=tuple(paths), limits=tuple(limits), resume=resume, widening=tuple(widening))

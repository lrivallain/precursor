"""What a satellite shares, changed by whom (ADR-0003 §16 as amended by #726).

One service behind both of the satellite's surfaces:

- its own area (``actor="area"``, its own page and origin) applies any change;
- the gateway's UI on this machine (``actor="ui"``) reads and narrows at once,
  and can only *propose* a change that widens: one proposal waits at a time,
  for at most 10 minutes, until the area approves or rejects it.
"""

from __future__ import annotations

import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from precursor.backend.services.loop_lock import LoopLock
from precursor.backend.services.satellite_node import policy
from precursor.backend.services.satellite_node.runtime_state import read_link_state
from precursor.backend.services.satellite_node.widening import Change, classify

if TYPE_CHECKING:
    from precursor.backend.services.satellite_node.link import SatelliteLink

Actor = Literal["ui", "area"]
PROPOSAL_TTL_SECONDS = 600.0
_ID_RE = re.compile(r"^[a-f0-9]{32}$")
_RESOLVED_KEPT = 20


class Conflict(Exception):
    """The policy changed since it was read: nothing applied."""


class NoApproval(Exception):
    """A widening with nowhere to approve it."""


class SaveFailed(Exception):
    """A pause or resume that couldn't be saved (the message says what holds)."""


@dataclass
class Proposal:
    id: str
    policy: dict[str, Any] | None  # None: only a resume
    base_version: str
    change: Change
    created: float

    def expired(self, now: float) -> bool:
        return now - self.created > PROPOSAL_TTL_SECONDS


@dataclass(frozen=True)
class Outcome:
    """What a change did: ``applied`` (with the new state) or ``proposed``."""

    kind: Literal["applied", "proposed"]
    state: dict[str, Any]
    proposal: Proposal | None = None


def valid_id(raw: str) -> bool:
    return bool(_ID_RE.match(raw))


def _agent_roots(rules: policy.Policy) -> set[str]:
    return {str(root.path) for root in rules.roots if root.agents}


class SatelliteSettings:
    def __init__(self, link: SatelliteLink, data_dir: str | Path, *, ui_origin: str) -> None:
        self._link = link
        self._data_dir = data_dir
        self.ui_origin = ui_origin
        self._lock = LoopLock()
        # False when the satellite has no own page (no area): nothing can approve.
        self.approvals = True
        self._pending: Proposal | None = None
        self._resolved: dict[str, str] = {}  # id -> "approved" | "rejected"

    def state(self) -> dict[str, Any]:
        cfg = self._link.config
        link = read_link_state(self._data_dir)
        current, problem, version = policy.read_for_edit(self._data_dir)
        return {
            "name": cfg.name,
            "gateway": cfg.url,
            "connected": bool(link and link.connected),
            "paused": cfg.paused,
            "policy": current,
            "policy_error": problem,
            "policy_version": version,
            "policy_file": str(policy.path_in(self._data_dir)),
            "gateway_ui": f"{self.ui_origin}/",
        }

    # -- changes -----------------------------------------------------------

    async def save(self, raw: object, version: object, actor: Actor) -> Outcome:
        async with self._lock:
            # One read: the diff shown for approval and its version come from
            # the same bytes, so a hand edit in between can't slip past it.
            current, on_disk = self._current()
            if version != on_disk:
                raise Conflict("The policy changed elsewhere since it was read: reload.")
            proposed = policy.parse(raw)  # strict, before anything else
            if actor == "ui":
                change = classify(current, proposed)
                if change.widens:
                    return self._propose(policy.as_json(proposed), change, on_disk)
            policy.save(self._data_dir, raw)
            await self._stop_lost_agents(current, proposed)
        return Outcome("applied", self.state())

    async def _stop_lost_agents(self, before: policy.Policy, after: policy.Policy) -> None:
        """A folder no longer lets agents run: its live sessions end now (the
        Copilot CLI stops; agents elsewhere start it again on their next turn)."""
        if _agent_roots(before) - _agent_roots(after):
            await self._link.stop_agents()

    async def pause(self) -> Outcome:
        """Always narrows: from either surface."""
        try:
            await self._link.pause()
        except OSError as exc:
            raise SaveFailed(
                f"Paused, but it couldn't be saved ({exc}): a restart shares again."
            ) from exc
        return Outcome("applied", self.state())

    async def resume(self, actor: Actor) -> Outcome:
        if actor == "ui":
            async with self._lock:
                current, on_disk = self._current()
                return self._propose(None, classify(current, current, resume=True), on_disk)
        self._resume()
        return Outcome("applied", self.state())

    def _resume(self) -> None:
        try:
            self._link.resume()
        except OSError as exc:
            raise SaveFailed(f"Still paused: it couldn't be saved ({exc}).") from exc

    def _current(self) -> tuple[policy.Policy, str]:
        """The policy now and its version, from one read. A broken file shares
        nothing (the tools refuse it): anything widens it."""
        current, version = policy.load_with_version(self._data_dir)
        return (current or policy.Policy()), version

    # -- proposals ---------------------------------------------------------

    def _propose(self, raw: dict[str, Any] | None, change: Change, base_version: str) -> Outcome:
        if not self.approvals:
            raise NoApproval(
                "This shares more, and this satellite has no window to approve it in "
                "(no IPv6 here): edit its policy.json by hand."
            )
        proposal = Proposal(
            id=secrets.token_hex(16),
            policy=raw,  # resolved, as the confirmation shows it
            base_version=base_version,
            change=change,
            created=time.monotonic(),
        )
        self._pending = proposal  # a new one replaces the one waiting
        return Outcome("proposed", self.state(), proposal)

    def proposal(self, proposal_id: str) -> Proposal | None:
        pending = self._pending
        if pending is None or pending.id != proposal_id:
            return None
        if pending.expired(time.monotonic()):
            self._pending = None
            return None
        return pending

    def status(self, proposal_id: str) -> str:
        """``pending``, ``approved``, ``rejected`` or ``gone`` (expired, replaced, unknown)."""
        if self.proposal(proposal_id) is not None:
            return "pending"
        return self._resolved.get(proposal_id, "gone")

    async def approve(self, proposal_id: str) -> dict[str, Any]:
        """From the area only. Applies the proposal unless the policy moved since."""
        async with self._lock:
            proposal = self.proposal(proposal_id)
            if proposal is None:
                raise LookupError("This request is no longer waiting.")
            self._pending = None
            if proposal.base_version != policy.file_version(self._data_dir):
                self._remember(proposal_id, "rejected")
                raise Conflict("The policy changed since this was asked: nothing was applied.")
            if proposal.policy is not None:
                self._check_unmoved(proposal)
                before = self._current()[0]
                policy.save(self._data_dir, proposal.policy)
                await self._stop_lost_agents(before, policy.parse(proposal.policy))
            if proposal.change.resume:
                self._resume()
            self._remember(proposal_id, "approved")
        return self.state()

    def _check_unmoved(self, proposal: Proposal) -> None:
        """Refuse a proposal whose folders now resolve elsewhere (one swapped
        for a link while it waited): the page showed other folders."""
        try:
            now = policy.as_json(policy.parse(proposal.policy))
        except policy.PolicyError:
            now = None
        if now != proposal.policy:
            self._remember(proposal.id, "rejected")
            raise Conflict(
                "A folder in this request changed since it was asked: nothing was applied."
            )

    def reject(self, proposal_id: str) -> None:
        if self.proposal(proposal_id) is None:
            raise LookupError("This request is no longer waiting.")
        self._pending = None
        self._remember(proposal_id, "rejected")

    def _remember(self, proposal_id: str, outcome: str) -> None:
        self._resolved[proposal_id] = outcome
        while len(self._resolved) > _RESOLVED_KEPT:
            self._resolved.pop(next(iter(self._resolved)))

"""Where an agent runs: this gateway, or a satellite (ADR-0003, issue #703, v3d).

A run whose ``satellite`` is set has its session created by that satellite's
Copilot CLI (``satellites.remote_agents``), in ``satellite_folder`` there.
Everything else about it is as for a local run: its events, approvals and
timeline are handled here. Its MCP servers run here too, reached through the
satellite's pipe: only ``precursor`` for now, the gateway's other servers
(with their credentials) being left out until they can be bridged.
"""

from __future__ import annotations

import contextlib
import logging
from typing import TYPE_CHECKING, Any

from precursor.backend.services.agents.mcp_scope import _PRECURSOR_SERVER

if TYPE_CHECKING:
    from precursor.backend.models import AgentRun
    from precursor.backend.services.agents.manager import AgentManager

logger = logging.getLogger(__name__)

LOST_REASON = "Satellite '{name}' went offline: its agent stopped there. Resume once it is back."


class AgentHosts:
    def __init__(self, manager: AgentManager) -> None:
        self._manager = manager
        # run id -> the satellite its live session is on, and the client it was
        # created with (a rebuilt client makes it stale)
        self._remote: dict[int, tuple[str, Any]] = {}

    async def client_for(self, run: AgentRun) -> Any:
        """The SDK client that creates this run's session."""
        if not run.satellite:
            assert self._manager._client is not None
            return self._manager._client
        from precursor.backend.services.satellites.remote_agents import runtime_of

        return await runtime_of(run.satellite).client()

    def adapt(self, run: AgentRun, kwargs: dict[str, Any]) -> None:
        """Turn a local session's settings into the satellite's.

        The folder is the satellite's; the ``precursor`` server, a command of
        this machine, becomes the satellite's pipe back to it (run here).
        """
        if not run.satellite:
            return
        from precursor.backend.services.satellites.remote_agents import runtime_of

        if not run.satellite_folder:
            raise ValueError(f"Agent run {run.id} runs on '{run.satellite}' but has no folder.")
        kwargs["working_directory"] = run.satellite_folder
        servers = (kwargs.get("mcp") or {}).get("servers") or {}
        bridged: dict[str, Any] = {}
        for name, config in servers.items():
            if name != _PRECURSOR_SERVER:
                logger.info(
                    "Agent run %s on %s: MCP server %s left out.", run.id, run.satellite, name
                )
                continue
            argv = [config["command"], *config.get("args", [])]
            bridged[name] = runtime_of(run.satellite).pipe_config(
                argv, config.get("env"), config.get("working_directory"), owner=run.id
            )
        if bridged:
            kwargs["mcp"] = {"servers": bridged}
        else:
            kwargs.pop("mcp", None)

    def track(self, run: AgentRun, client: Any) -> None:
        if run.satellite:
            self._remote[run.id] = (run.satellite, client)

    def forget(self, run_id: int) -> None:
        if self._remote.pop(run_id, None) is not None:
            from precursor.backend.services.satellites.remote_agents import release

            release(run_id)

    def satellite_of(self, run_id: int) -> str | None:
        found = self._remote.get(run_id)
        return found[0] if found else None

    def is_stale(self, run_id: int) -> bool:
        """A remote run whose session was made by a client that is no longer live."""
        found = self._remote.get(run_id)
        if found is None:
            return False
        from precursor.backend.services.satellites.remote_agents import runtime_of

        satellite, client = found
        return not runtime_of(satellite).serves(client)

    async def satellite_lost(self, name: str) -> None:
        """Its link dropped: its runs' sessions are gone. Interrupt the busy ones."""
        from precursor.backend.models import AgentRun
        from precursor.backend.services.events import publish_agent_changed

        m = self._manager
        for run_id in [r for r, (sat, _client) in self._remote.items() if sat == name]:
            busy = (AgentRun.status.in_(("running", "needs_approval")),)
            interrupted = await m._patch_run(
                run_id, only_if=busy, status="interrupted", error=LOST_REASON.format(name=name)
            )
            with contextlib.suppress(Exception):
                await m._teardown_run(run_id)
            self.forget(run_id)
            if interrupted:
                run = await m._run(run_id)
                if run is not None:
                    await publish_agent_changed(agent_session_id=run.agent_id)

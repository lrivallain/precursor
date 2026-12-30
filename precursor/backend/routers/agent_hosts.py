"""Where an agent runs: this gateway, or a folder of a satellite (#703, v3d).

Apart from ``routers/agents.py`` (over its size limit). Changing it drops the
agent's live session, so the next one is created where it now runs; a session
lives on its machine, so a run started elsewhere starts a new conversation.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.db import get_session
from precursor.backend.routers.agents import _get_or_404
from precursor.backend.schemas.agent import AgentHostRead, AgentHostUpdate
from precursor.backend.services.agents.host_check import checked_host
from precursor.backend.services.definitions import writer as definition_writer

router = APIRouter(prefix="/api/agents", tags=["agents"])

_BUSY = frozenset({"pending", "running", "needs_approval"})


@router.put("/{agent_id}/host", response_model=AgentHostRead)
async def set_agent_host(
    agent_id: str, payload: AgentHostUpdate, session: AsyncSession = Depends(get_session)
) -> AgentHostRead:
    agent = await _get_or_404(session, agent_id)
    if agent.status in _BUSY:
        raise HTTPException(status.HTTP_409_CONFLICT, "Stop the agent before moving it.")
    host = await checked_host(session, payload.satellite, payload.folder)
    if host != (agent.satellite, agent.satellite_folder):
        # Its next turn opens a run where it runs now, even after a workflow step
        # ran it elsewhere (a step's run is not taken for a moved agent's).
        agent.current_run_id = None
    agent.satellite, agent.satellite_folder = host
    # Files mode: a linked agent's file says where it runs, as for its other settings.
    await definition_writer.save_agent(session, agent)
    await session.commit()
    from precursor.backend.services.agents.manager import get_agent_manager

    await get_agent_manager().teardown_session(agent.id)
    return AgentHostRead(satellite=agent.satellite, folder=agent.satellite_folder)

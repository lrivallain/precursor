"""Where an agent runs: this gateway, or a folder of a satellite (#703, v3d).

Apart from ``routers/agents.py`` (over its size limit). Changing it drops the
agent's live session, so the next one is created where it now runs; a session
lives on its machine, so a run started elsewhere starts a new conversation.
"""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.db import get_session
from precursor.backend.routers.agents import _get_or_404
from precursor.backend.schemas.agent import AgentHostRead, AgentHostUpdate
from precursor.backend.services.remote_access import sessions as remote_sessions

router = APIRouter(prefix="/api/agents", tags=["agents"])

# An absolute path on a Mac, Linux or Windows machine (the satellite checks it).
_ABSOLUTE = re.compile(r"^(/|[A-Za-z]:[\\/]|\\\\)")
_BUSY = frozenset({"running", "needs_approval"})


@router.put("/{agent_id}/host", response_model=AgentHostRead)
async def set_agent_host(
    agent_id: str, payload: AgentHostUpdate, session: AsyncSession = Depends(get_session)
) -> AgentHostRead:
    agent = await _get_or_404(session, agent_id)
    if agent.status in _BUSY:
        raise HTTPException(status.HTTP_409_CONFLICT, "Stop the agent before moving it.")
    folder = (payload.folder or "").strip() or None
    if payload.satellite is not None:
        paired = remote_sessions.satellite_names(await remote_sessions.load(session))
        if payload.satellite not in paired:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "No such satellite.")
        if folder is None or not _ABSOLUTE.match(folder):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "Name the folder on the satellite, as an absolute path.",
            )
    else:
        folder = None
    agent.satellite, agent.satellite_folder = payload.satellite, folder
    await session.commit()
    from precursor.backend.services.agents.manager import get_agent_manager

    await get_agent_manager().teardown_session(agent.id)
    return AgentHostRead(satellite=agent.satellite, folder=agent.satellite_folder)

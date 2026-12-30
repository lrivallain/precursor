"""Create an agent session and launch it: shared by the agents router and sub-sessions."""

from __future__ import annotations

from fastapi import HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.models import AgentSession
from precursor.backend.services.agents import runtime
from precursor.backend.services.agents.host_check import checked_host
from precursor.backend.services.agents.manager import get_agent_manager
from precursor.backend.services.agents.mcp_scope import normalize_mcp_scope
from precursor.backend.services.app_settings import resolve_agents_enabled
from precursor.backend.services.definitions import writer as definition_writer
from precursor.backend.services.events import publish_agent_changed


async def require_runtime(session: AsyncSession) -> None:
    """Reject the request unless Agents mode is enabled *and* usable."""
    if not await resolve_agents_enabled(session):
        raise HTTPException(status.HTTP_409_CONFLICT, "Agents mode is disabled")
    ok, detail = runtime.agents_available()
    if not ok:
        raise HTTPException(status.HTTP_409_CONFLICT, f"Agents runtime unavailable: {detail}")


async def spawn_agent(
    session: AsyncSession,
    *,
    title: str,
    task_prompt: str,
    model: str | None,
    topic_id: int | None,
    chat_id: int | None,
    role: str | None,
    mcp_servers: str | None,
    autonomy_enabled: bool,
    max_steps: int,
    approval_policy: str | None,
    token_budget: int | None,
    max_retries: int,
    blueprint_id: int | None,
    start: bool,
    satellite: str | None = None,
    satellite_folder: str | None = None,
) -> AgentSession:
    """Persist a new agent row and launch it when ``start``.

    ``start=False`` parks the agent in the ``waiting`` state instead of ``pending``:
    it is armed but idle until a trigger fires (a webhook or a manual "Start now").
    A ``waiting`` agent is never swept up automatically — only its explicit trigger
    launches it.
    """
    # Where it runs (#703): checked here for every caller (``HostError`` is a 422).
    satellite, satellite_folder = await checked_host(session, satellite, satellite_folder)
    agent = AgentSession(
        title=title,
        task_prompt=task_prompt,
        model=model,
        topic_id=topic_id,
        chat_id=chat_id,
        role=role,
        mcp_servers=normalize_mcp_scope(mcp_servers),
        autonomy_enabled=autonomy_enabled,
        max_steps=max_steps,
        approval_policy=approval_policy,
        token_budget=token_budget,
        max_retries=max_retries,
        blueprint_id=blueprint_id,
        satellite=satellite,
        satellite_folder=satellite_folder,
        status="pending" if start else "waiting",
    )
    session.add(agent)
    await session.flush()
    # Files mode: declared by a new file from the start — written before the
    # commit, so nothing can start the agent before its file exists.
    await definition_writer.save_agent(session, agent)
    await session.commit()
    await session.refresh(agent)

    await publish_agent_changed(
        agent_session_id=agent.id, topic_id=agent.topic_id, chat_id=agent.chat_id
    )
    if start:
        mgr = get_agent_manager()
        mgr.enqueue(mgr.start_task(agent.id))
    return agent

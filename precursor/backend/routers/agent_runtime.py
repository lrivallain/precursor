"""Agents runtime routes: status, CLI install, in-process start, restart.

Deliberately **not** behind the agents router's ``_require_runtime``: they exist
for when the runtime is missing, and gating them would make that unfixable.
Included before that router, whose ``GET /{agent_id}`` would otherwise shadow
``GET /runtime``.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.concurrency import run_in_threadpool

from precursor.backend import supervisor
from precursor.backend.db import get_session
from precursor.backend.models import AgentEventRecord
from precursor.backend.schemas.agent import AgentProvisionJob, AgentRuntimeStatus
from precursor.backend.services.agents import provision, runtime
from precursor.backend.services.agents.manager import get_agent_manager

router = APIRouter(prefix="/api/agents/runtime", tags=["agents"])


async def _runtime_status(session: AsyncSession) -> AgentRuntimeStatus:
    ok, detail = runtime.agents_available()
    can_install, install_reason = provision.download_supported()
    can_restart, restart_reason = supervisor.restartable()
    job = provision.current_job()
    return AgentRuntimeStatus(
        available=ok,
        unavailable_reason=None if ok else detail,
        runtime_started=get_agent_manager().ready,
        start_error=get_agent_manager().start_error,
        cli_outdated=get_agent_manager().cli_outdated,
        cli_missing=get_agent_manager().cli_missing,
        sdk_installed=runtime.sdk_installed(),
        cli_path=runtime.runtime_binary_path(),
        can_install_cli=can_install,
        install_blocked_reason=None if can_install else install_reason,
        can_restart=can_restart,
        restart_blocked_reason=None if can_restart else restart_reason,
        has_archived_events=await _has_archived_events(session),
        job=AgentProvisionJob.model_validate(job.as_dict()) if job else None,
    )


async def _has_archived_events(session: AsyncSession) -> bool:
    """Whether any archived agent timeline survives on disk.

    Existence, not a count: ``agent_events`` is the fastest-growing table in a
    busy install and this is read from a polled endpoint, so ``LIMIT 1`` is the
    only shape that stays cheap. The caller only needs the boolean anyway —
    "is there history the retention sweep is still pruning?".
    """
    return (await session.execute(select(AgentEventRecord.id).limit(1))).first() is not None


@router.get("", response_model=AgentRuntimeStatus)
async def get_agent_runtime(
    session: AsyncSession = Depends(get_session),
) -> AgentRuntimeStatus:
    """Runtime capability, plus whatever provisioning job is in flight.

    One endpoint, so the panel's polling during a download stays one request.
    """
    return await _runtime_status(session)


@router.post("/cli", response_model=AgentRuntimeStatus)
async def install_agent_cli(
    session: AsyncSession = Depends(get_session),
) -> AgentRuntimeStatus:
    """Start downloading the native Copilot CLI (~100 MB).

    Returns immediately: the download outlives a request, so progress is read
    back from ``GET /runtime``. Starting twice is a no-op.
    """
    provision.start_download()
    return await _runtime_status(session)


@router.post("/start", response_model=AgentRuntimeStatus)
async def start_agent_runtime(
    session: AsyncSession = Depends(get_session),
) -> AgentRuntimeStatus:
    """Try starting the runtime in this process again, e.g. after fixing the CLI.

    A no-op when it's already running or Agents mode is off; the status then
    says why it still isn't up.
    """
    await get_agent_manager().start()
    return await _runtime_status(session)


@router.post("/restart", status_code=status.HTTP_202_ACCEPTED)
async def restart_for_agent_runtime() -> Response:
    """Restart this instance so a freshly provisioned runtime is picked up.

    Only needed when the runtime could not be started in-process. The work is
    handed to a detached child, so this response is the last thing this process
    sends.
    """
    try:
        await run_in_threadpool(supervisor.request_detached_restart)
    except supervisor.SupervisorError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, str(exc)) from exc
    return Response(status_code=status.HTTP_202_ACCEPTED)

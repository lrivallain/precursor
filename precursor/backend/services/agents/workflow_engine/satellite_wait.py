"""Workflow steps that wait for a satellite (ADR-0003, issue #703, v3b).

A step whose tool scope names a satellite that is offline doesn't start: its
attempt is recorded as ``waiting``, with the satellite and a deadline, and its
agent run stays pending. It starts as soon as the satellite connects
(``satellites.online``) or a later tick finds it back, and fails through the
step's ``on_error`` policy once the deadline passes. A retry waits again.

Only satellites the step names count: a step on "all servers" can't say which
machine it will need, so it never waits. The wait happens before the step's
agent runs, never in the middle of a call.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import select

from precursor.backend.clock import utcnow
from precursor.backend.models import AgentSession, AppSetting
from precursor.backend.models.agent_run import AgentRun
from precursor.backend.models.workflow import Workflow, WorkflowRun, WorkflowRunStep
from precursor.backend.services.agents.mcp_scope import parse_mcp_scope
from precursor.backend.services.agents.workflow_engine.common import (
    _load_workflow,
    _ordered_steps,
    _publish,
    _workflow_lock,
)

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from precursor.backend.services.agents.manager import AgentManager

logger = logging.getLogger(__name__)

WAITING = "waiting"
SETTING = "workflows_satellite_wait_seconds"
DEFAULT_WAIT_SECONDS = 3600
MAX_WAIT_SECONDS = 7 * 24 * 3600


async def wait_seconds(session: AsyncSession) -> int:
    """How long a step waits for a satellite (Settings → Workflows); 0 = not at all."""
    row = await session.get(AppSetting, SETTING)
    try:
        value = json.loads(row.value) if row is not None else None
    except (TypeError, ValueError):
        value = None
    if not isinstance(value, int) or isinstance(value, bool):
        value = DEFAULT_WAIT_SECONDS
    return max(0, min(value, MAX_WAIT_SECONDS))


def needed(agent_run: AgentRun) -> list[str]:
    """The paired satellites this step's run needs: the one it runs on, and
    those it is scoped to."""
    names = {agent_run.satellite} if agent_run.satellite else set()
    scope = parse_mcp_scope(agent_run.mcp_servers) if agent_run.use_mcp else None
    if scope:
        from precursor.backend.services.mcp.client import get_mcp_client_manager

        names |= scope & get_mcp_client_manager().satellite_names()
    return sorted(names)


def _offline(names: list[str]) -> str | None:
    from precursor.backend.services.satellites.hub import get_hub

    hub = get_hub()
    return next((name for name in names if not hub.online(name)), None)


async def hold(
    session: AsyncSession,
    run_step: WorkflowRunStep,
    agent_run: AgentRun,
    previous_run_id: int | None,
) -> bool:
    """Keep an attempt from starting while a satellite it needs is offline.

    Its run stays pending, and not the agent's current run, ``previous_run_id``
    staying so: a message or a Stop sent to the agent meanwhile must not land
    on the step's run (it would complete the step with a chat reply).
    """
    missing = _offline(needed(agent_run))
    if missing is None:
        return False
    wait = await wait_seconds(session)
    if wait <= 0:
        return False  # waiting is off: the step runs and its calls say "offline"
    agent = await session.get(AgentSession, agent_run.agent_id)
    if agent is not None and agent.current_run_id == agent_run.id:
        previous = await session.get(AgentRun, previous_run_id) if previous_run_id else None
        same_run = previous is not None and previous.workflow_run_id == agent_run.workflow_run_id
        # An earlier execution of this same workflow run (a gate loop-back) is
        # not put back either: a reply on it would read as this step's.
        agent.current_run_id = None if same_run else previous_run_id
    run_step.status = WAITING
    run_step.waiting_for = missing
    run_step.waiting_until = utcnow() + timedelta(seconds=wait)
    logger.info("Workflow step %s waits for satellite %s.", run_step.id, missing)
    return True


async def release_waiting(
    session: AsyncSession, manager: AgentManager, satellite: str | None = None
) -> int:
    """Start the waiting steps whose satellites are back; fail those out of time.

    ``satellite`` narrows it to the steps waiting for that one (it just
    connected); without it, every waiting step is looked at (a tick).
    """
    query = (
        select(WorkflowRunStep.id, WorkflowRun.workflow_id)
        .join(WorkflowRun, WorkflowRun.id == WorkflowRunStep.run_id)
        .where(WorkflowRunStep.status == WAITING)
    )
    if satellite is not None:
        query = query.where(WorkflowRunStep.waiting_for == satellite)
    rows = (await session.execute(query)).tuples().all()
    moved = 0
    for step_id, workflow_id in rows:
        # Under the advance lock: a connect and a tick (or a cancel) may reach
        # the same step at once, and it must start once at most.
        async with _workflow_lock(workflow_id):
            session.expire_all()
            try:
                if await _settle(session, manager, step_id, workflow_id):
                    moved += 1
            except Exception:
                # One broken step must not hold up the others, now or at every tick.
                logger.exception(
                    "Could not settle workflow step %s waiting for a satellite", step_id
                )
                await session.rollback()
    return moved


def _aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value


async def _settle(
    session: AsyncSession, manager: AgentManager, step_id: int, workflow_id: int
) -> bool:
    run_step = await session.get(WorkflowRunStep, step_id)
    if run_step is None or run_step.status != WAITING:
        return False
    workflow = await _load_workflow(session, workflow_id)
    agent_run = (
        await session.get(AgentRun, run_step.agent_run_id) if run_step.agent_run_id else None
    )
    if workflow is not None and workflow.status == "paused":
        return False  # kept waiting until the run is resumed
    if (
        workflow is None
        or workflow.status != "running"
        or workflow.current_run_id != run_step.run_id
        or agent_run is None
        or run_step.agent_id is None
    ):
        await _drop(session, run_step, agent_run, workflow)
        return True
    if agent_run.status != "pending":
        # Started or stopped some other way meanwhile: never run it from here.
        await _fail(session, manager, workflow, run_step, agent_run, "Its run was stopped.")
        return True
    missing = _offline(needed(agent_run))
    until = _aware(run_step.waiting_until)
    expired = until is not None and utcnow() >= until
    if missing is None and not expired:
        await _start(session, manager, workflow, run_step, agent_run)
        return True
    if not expired:
        if missing != run_step.waiting_for:
            run_step.waiting_for = missing
            await session.commit()
            await _publish(workflow)
        return False
    # Past its deadline, even if the satellite is back now (it reconnected
    # between two ticks, or while the gateway was down): its policy decides.
    missing = missing or run_step.waiting_for or "?"
    started = _aware(run_step.started_at) or utcnow()
    minutes = max(1, round((utcnow() - started).total_seconds() / 60))
    reason = f"Satellite '{missing}' stayed offline for {minutes} min: the step didn't run."
    await _fail(session, manager, workflow, run_step, agent_run, reason)
    return True


async def _drop(
    session: AsyncSession,
    run_step: WorkflowRunStep,
    agent_run: AgentRun | None,
    workflow: Workflow | None,
) -> None:
    """The run moved on (cancelled, failed, replaced): this attempt never starts."""
    run_step.status = "cancelled"
    run_step.finished_at = utcnow()
    run_step.waiting_until = None
    cancel_pending(agent_run)
    await session.commit()
    if workflow is not None:
        await _publish(workflow)


def cancel_pending(agent_run: AgentRun | None) -> None:
    """Close a waiting attempt's run that never started."""
    if agent_run is not None and agent_run.status == "pending":
        agent_run.status = "cancelled"
        agent_run.finished_at = utcnow()


async def _start(
    session: AsyncSession,
    manager: AgentManager,
    workflow: Workflow,
    run_step: WorkflowRunStep,
    agent_run: AgentRun,
) -> None:
    run_step.status = "running"
    run_step.started_at = utcnow()  # the step's watchdog counts from here
    run_step.waiting_for = None
    run_step.waiting_until = None
    agent_run.started_at = utcnow()
    agent_id = run_step.agent_id
    assert agent_id is not None
    agent = await session.get(AgentSession, agent_id)
    if agent is not None:
        agent.current_run_id = agent_run.id  # now it is the agent's turn
    await session.commit()
    await _publish(workflow)
    logger.info("Workflow step %s starts: its satellites are back.", run_step.id)
    manager.enqueue(
        manager.start_task(agent_id, extra_context=run_step.input_context, run_id=agent_run.id)
    )


async def _fail(
    session: AsyncSession,
    manager: AgentManager,
    workflow: Workflow,
    run_step: WorkflowRunStep,
    agent_run: AgentRun,
    reason: str,
) -> None:
    """Fail the attempt through its step's ``on_error`` policy (a retry waits again)."""
    from precursor.backend.services.agents.workflow_engine.steps import _apply_failure_policy

    if agent_run.status == "pending":
        agent_run.status = "failed"
        agent_run.error = reason
        agent_run.finished_at = utcnow()
    steps = _ordered_steps(workflow)
    idx = next((i for i, s in enumerate(steps) if s.id == workflow.current_step_id), None)
    agent_id = run_step.agent_id
    if idx is None or agent_id is None:
        await _drop(session, run_step, agent_run, workflow)
        return
    run_step.waiting_until = None
    await _apply_failure_policy(session, manager, workflow, steps, idx, agent_id, reason)
    await session.commit()

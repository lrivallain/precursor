"""Starting a workflow on its schedule, and saying why a scheduled run didn't start.

Started by hand, a refused run is answered on the spot. Started by the
scheduler, nobody is there: the reason is kept on the workflow
(``schedule_error``, cleared when a run starts) and announced once per new
reason, not at every due time it keeps the workflow from running.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from sqlalchemy import select

from precursor.backend.models.agent_session import AgentSession
from precursor.backend.models.workflow import Workflow, WorkflowStep
from precursor.backend.services.agents.workflow_engine.advance import start_workflow
from precursor.backend.services.definitions import anchors as definition_anchors
from precursor.backend.services.events import publish_workflow_changed

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from precursor.backend.services.agents.manager import AgentManager

logger = logging.getLogger(__name__)

_MAX_REASON = 2000


async def start_scheduled_workflow(
    session: AsyncSession, manager: AgentManager, workflow_id: int
) -> Workflow | None:
    """Start a due scheduled run; record why if its definition files refuse it.

    A :class:`DefinitionFileError` (changes waiting for review, a file that
    can't be read) is an expected refusal: it is logged as a warning and kept
    on the workflow, and ``None`` is returned. Any other error propagates.
    """
    try:
        return await start_workflow(session, manager, workflow_id, trigger="schedule")
    except definition_anchors.DefinitionFileError as exc:
        logger.warning("Scheduled workflow %s didn't start: %s", workflow_id, exc)
        await session.rollback()
        await record_schedule_error(session, workflow_id, str(exc))
        return None


async def record_schedule_error(session: AsyncSession, workflow_id: int, reason: str) -> bool:
    """Keep why a scheduled run didn't start; ``True`` when it is a new reason.

    Only a new reason is stored and announced (with ``message`` on the
    ``workflow.changed`` event, which the client turns into a notification),
    so a hold that lasts for days notifies once. A repeat still sends a plain
    change: the scheduler moved ``next_run_at`` on, and open views re-fetch it.
    """
    workflow = await session.get(Workflow, workflow_id)
    if workflow is None:
        return False
    reason = reason[:_MAX_REASON]
    if workflow.schedule_error == reason:
        await publish_workflow_changed(workflow.id)
        return False
    workflow.schedule_error = reason
    await session.commit()
    await publish_workflow_changed(workflow.id, name=workflow.name, message=reason)
    return True


async def lift_schedule_errors(
    session: AsyncSession, accepted: AgentSession | Workflow
) -> list[int]:
    """Forget the holds a review may have lifted; the ids of the workflows changed.

    Accepting a workflow's file, or the file of an agent its steps run, may be
    what held its scheduled runs. The caller commits. If something still holds
    the workflow, its next due run records (and announces) that.
    """
    if isinstance(accepted, Workflow):
        which = Workflow.id == accepted.id
    else:
        which = Workflow.id.in_(
            select(WorkflowStep.workflow_id).where(WorkflowStep.agent_id == accepted.id)
        )
    held = (
        await session.execute(select(Workflow).where(which, Workflow.schedule_error.is_not(None)))
    ).scalars()
    lifted = []
    for workflow in held:
        workflow.schedule_error = None
        lifted.append(workflow.id)
    return lifted

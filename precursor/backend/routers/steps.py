"""Step-by-step plans — a long ask worked as a tree of steps, then consolidated.

Thin HTTP surface over :mod:`precursor.backend.services.step_plans` (data and
rules) and :mod:`precursor.backend.services.step_plan_llm` (the model-driven
actions). Every mutation publishes ``step-plan.changed`` so other windows
refresh.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.db import get_session
from precursor.backend.models.step_plan import (
    AUTHOR_USER,
    PLAN_DONE,
    Step,
    StepPlan,
)
from precursor.backend.routers.deps import turn_refusals
from precursor.backend.schemas.chat import ChatRead
from precursor.backend.schemas.message import MessageRead
from precursor.backend.schemas.step_plan import (
    ArtifactDraftResult,
    ConsolidateRequest,
    FinalDraftResult,
    FinalVersionRead,
    FinalWrite,
    SendToTopicRequest,
    StepArtifactRevert,
    StepArtifactVersionRead,
    StepArtifactWrite,
    StepCreate,
    StepGenerateRequest,
    StepMove,
    StepPlanAmendRequest,
    StepPlanCreate,
    StepPlanItem,
    StepPlanRead,
    StepPlanReview,
    StepPlanUpdate,
    StepRead,
    StepStartRequest,
    StepStatusUpdate,
    StepUpdate,
    UseMessageRequest,
)
from precursor.backend.services import step_plan_llm as llm
from precursor.backend.services import step_plan_runner as runner
from precursor.backend.services import step_plans as svc
from precursor.backend.services.events import publish_step_plan_changed
from precursor.backend.services.side_chats import to_chat_read

# Archiving, deleting and opening a conversation stay possible on an archived plan.
_ARCHIVE_EXEMPT_ROUTES = frozenset(
    {
        "/api/step-plans/{plan_id}/archive",
        "/api/step-plans/{plan_id}/unarchive",
        "/api/step-plans/{plan_id}",
        "/api/step-plans/{plan_id}/consolidation/chat",
        "/api/steps/{step_id}/chat",
    }
)


async def reject_archived_writes(
    request: Request, session: AsyncSession = Depends(get_session)
) -> None:
    """An archived plan is read-only until it is restored."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    route = request.scope.get("route")
    path = getattr(route, "path", "")
    if path in _ARCHIVE_EXEMPT_ROUTES and (request.method != "PATCH"):
        return
    plan_id = request.path_params.get("plan_id")
    if plan_id is None and "step_id" in request.path_params:
        step = await session.get(Step, int(request.path_params["step_id"]))
        plan_id = step.plan_id if step is not None else None
    if plan_id is None:
        return
    plan = await session.get(StepPlan, int(plan_id))
    if plan is not None:
        svc.require_unarchived(plan)


router = APIRouter(
    prefix="/api/step-plans", tags=["step-plans"], dependencies=[Depends(reject_archived_writes)]
)
steps_router = APIRouter(
    prefix="/api/steps", tags=["step-plans"], dependencies=[Depends(reject_archived_writes)]
)


async def _plan(session: AsyncSession, plan_id: int) -> StepPlanRead:
    return await svc.to_plan_read(session, await svc.get_plan(session, plan_id))


async def _step(session: AsyncSession, step_id: int) -> StepRead:
    return await svc.read_step(session, await svc.get_step(session, step_id))


# --- plans --------------------------------------------------------------------


@router.get("", response_model=list[StepPlanItem])
async def list_plans(
    topic_id: int | None = None,
    chat_id: int | None = None,
    session: AsyncSession = Depends(get_session),
) -> list[StepPlanItem]:
    return await svc.list_plans(session, topic_id, chat_id)


@router.get("/archived", response_model=list[StepPlanItem])
async def list_archived_plans(session: AsyncSession = Depends(get_session)) -> list[StepPlanItem]:
    return await svc.list_plans(session, archived=True)


@router.post("", response_model=StepPlanRead, status_code=status.HTTP_201_CREATED)
async def create_plan(
    payload: StepPlanCreate, session: AsyncSession = Depends(get_session)
) -> StepPlanRead:
    plan = await svc.create_plan(session, payload)
    if payload.propose:
        try:
            await llm.suggest_steps(session, plan.id, mode="initial")
        finally:
            # The plan exists either way; a failed proposal just leaves it empty.
            await publish_step_plan_changed(plan.id)
    await publish_step_plan_changed(plan.id)
    return await _plan(session, plan.id)


@router.get("/{plan_id}", response_model=StepPlanRead)
async def get_plan(plan_id: int, session: AsyncSession = Depends(get_session)) -> StepPlanRead:
    return await _plan(session, plan_id)


@router.patch("/{plan_id}", response_model=StepPlanRead)
async def update_plan(
    plan_id: int, payload: StepPlanUpdate, session: AsyncSession = Depends(get_session)
) -> StepPlanRead:
    await svc.update_plan(session, plan_id, payload)
    await publish_step_plan_changed(plan_id)
    return await _plan(session, plan_id)


@router.post("/{plan_id}/amend", response_model=StepPlanRead)
async def amend_plan(
    plan_id: int, payload: StepPlanAmendRequest, session: AsyncSession = Depends(get_session)
) -> StepPlanRead:
    await svc.amend_plan(session, plan_id, payload)
    await publish_step_plan_changed(plan_id)
    return await _plan(session, plan_id)


@router.post("/{plan_id}/archive", response_model=StepPlanRead)
async def archive_plan(plan_id: int, session: AsyncSession = Depends(get_session)) -> StepPlanRead:
    await svc.set_archived(session, plan_id, archived=True)
    await publish_step_plan_changed(plan_id)
    return await _plan(session, plan_id)


@router.post("/{plan_id}/unarchive", response_model=StepPlanRead)
async def unarchive_plan(
    plan_id: int, session: AsyncSession = Depends(get_session)
) -> StepPlanRead:
    await svc.set_archived(session, plan_id, archived=False)
    await publish_step_plan_changed(plan_id)
    return await _plan(session, plan_id)


@router.delete("/{plan_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_plan(plan_id: int, session: AsyncSession = Depends(get_session)) -> Response:
    await svc.delete_plan(session, plan_id)
    await publish_step_plan_changed(plan_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/{plan_id}/propose", response_model=StepPlanRead)
async def propose_steps(
    plan_id: int,
    payload: StepGenerateRequest | None = None,
    session: AsyncSession = Depends(get_session),
) -> StepPlanRead:
    """(Re)suggest the steps; earlier suggestions that weren't accepted go."""
    await llm.suggest_steps(
        session, plan_id, mode="initial", instructions=payload.instructions if payload else None
    )
    await publish_step_plan_changed(plan_id)
    return await _plan(session, plan_id)


@router.post("/{plan_id}/suggest-missing", response_model=StepPlanRead)
async def suggest_missing(
    plan_id: int,
    payload: StepGenerateRequest | None = None,
    session: AsyncSession = Depends(get_session),
) -> StepPlanRead:
    """Ask the model what the plan still misses; suggestions arrive as proposals."""
    await llm.suggest_steps(
        session, plan_id, mode="missing", instructions=payload.instructions if payload else None
    )
    await publish_step_plan_changed(plan_id)
    return await _plan(session, plan_id)


@router.post("/{plan_id}/start", response_model=StepPlanRead)
async def start_plan(
    plan_id: int,
    payload: StepStartRequest | None = None,
    session: AsyncSession = Depends(get_session),
) -> StepPlanRead:
    await runner.activate(
        session, plan_id, accept_proposed=payload.accept_proposed if payload else True
    )
    await publish_step_plan_changed(plan_id)
    return await _plan(session, plan_id)


@router.post("/{plan_id}/complete", response_model=StepPlanRead)
async def complete_plan(plan_id: int, session: AsyncSession = Depends(get_session)) -> StepPlanRead:
    """Mark the plan done once its final output is built from approved steps."""
    await svc.complete_plan(session, plan_id)
    await publish_step_plan_changed(plan_id)
    return await _plan(session, plan_id)


@router.post("/{plan_id}/auto/start", response_model=StepPlanRead)
async def start_auto(plan_id: int, session: AsyncSession = Depends(get_session)) -> StepPlanRead:
    """Start (or resume) the automated run: it drafts and scores, never validates."""
    await runner.start(session, plan_id)
    await publish_step_plan_changed(plan_id)
    return await _plan(session, plan_id)


@router.post("/{plan_id}/launch", response_model=StepPlanRead)
async def launch(plan_id: int, session: AsyncSession = Depends(get_session)) -> StepPlanRead:
    """Confirm a plan drafted by a model: accept its steps and start the automated run."""
    await runner.launch(session, plan_id)
    await publish_step_plan_changed(plan_id)
    return await _plan(session, plan_id)


@router.post("/{plan_id}/auto/pause", response_model=StepPlanRead)
async def pause_auto(plan_id: int, session: AsyncSession = Depends(get_session)) -> StepPlanRead:
    """Stop the run once the step in flight is done."""
    await runner.pause(session, plan_id)
    await publish_step_plan_changed(plan_id)
    return await _plan(session, plan_id)


@router.post("/{plan_id}/assess", response_model=StepPlanRead)
async def assess_plan(plan_id: int, session: AsyncSession = Depends(get_session)) -> StepPlanRead:
    """Model self-assessment of the whole result against the original ask."""
    await llm.assess_plan(session, plan_id)
    await publish_step_plan_changed(plan_id)
    return await _plan(session, plan_id)


@router.post("/{plan_id}/steps", response_model=StepRead, status_code=status.HTTP_201_CREATED)
async def create_step(
    plan_id: int, payload: StepCreate, session: AsyncSession = Depends(get_session)
) -> StepRead:
    plan = await svc.get_plan(session, plan_id)
    step = await svc.create_step(session, plan, payload)
    await publish_step_plan_changed(plan_id)
    return await _step(session, step.id)


@router.post("/{plan_id}/review", response_model=StepPlanReview)
async def review_plan(plan_id: int, session: AsyncSession = Depends(get_session)) -> StepPlanReview:
    """A read-only critique of the plan: gaps, contradictions, weak steps."""
    return StepPlanReview(text=await llm.review_plan(session, plan_id))


@router.post("/{plan_id}/consolidation/chat", response_model=ChatRead)
async def consolidation_chat(
    plan_id: int, session: AsyncSession = Depends(get_session)
) -> ChatRead:
    chat = await svc.ensure_consolidation_chat(session, plan_id)
    await publish_step_plan_changed(plan_id)
    return await to_chat_read(session, chat)


@router.post("/{plan_id}/consolidate/generate", response_model=FinalDraftResult)
async def generate_final(
    plan_id: int,
    payload: ConsolidateRequest | None = None,
    session: AsyncSession = Depends(get_session),
) -> FinalDraftResult:
    plan = await svc.get_plan(session, plan_id)
    # A delegated plan finishes when its final output reaches the topic, so the model is woken.
    delegated = plan.delegation_policy is not None and (
        plan.source_topic_id is not None or plan.source_chat_id is not None
    )
    with turn_refusals():
        draft = await llm.generate_final(
            session,
            plan_id,
            instructions=payload.instructions if payload else None,
            force=payload.force if payload else False,
            complete=not delegated,
        )
    await publish_step_plan_changed(plan_id)
    return FinalDraftResult(plan=await _plan(session, plan_id), outcome=draft.outcome)


@router.post("/{plan_id}/final/from-message", response_model=StepPlanRead)
async def final_from_message(
    plan_id: int, payload: UseMessageRequest, session: AsyncSession = Depends(get_session)
) -> StepPlanRead:
    await llm.use_message_as_final(session, plan_id, payload.message_id, complete=True)
    await publish_step_plan_changed(plan_id)
    return await _plan(session, plan_id)


@router.put("/{plan_id}/final", response_model=StepPlanRead)
async def write_final(
    plan_id: int, payload: FinalWrite, session: AsyncSession = Depends(get_session)
) -> StepPlanRead:
    await llm.save_final(session, plan_id, payload.content)
    await publish_step_plan_changed(plan_id)
    return await _plan(session, plan_id)


@router.get("/{plan_id}/final/versions", response_model=list[FinalVersionRead])
async def list_final_versions(
    plan_id: int, session: AsyncSession = Depends(get_session)
) -> list[FinalVersionRead]:
    return await svc.list_final_versions(session, plan_id)


@router.post("/{plan_id}/final/revert", response_model=StepPlanRead)
async def revert_final(
    plan_id: int, payload: StepArtifactRevert, session: AsyncSession = Depends(get_session)
) -> StepPlanRead:
    await llm.revert_final(session, plan_id, payload.version)
    await publish_step_plan_changed(plan_id)
    return await _plan(session, plan_id)


@router.post("/{plan_id}/send-to-topic", response_model=MessageRead)
@router.post("/{plan_id}/send-to-source", response_model=MessageRead)
async def send_to_source(
    plan_id: int,
    payload: SendToTopicRequest | None = None,
    session: AsyncSession = Depends(get_session),
) -> MessageRead:
    plan, message = await llm.send_to_source(
        session,
        plan_id,
        payload.text if payload else None,
        force=payload.force if payload else False,
    )
    if (
        plan.delegation_policy in ("manual", "balanced", "plan")
        and plan.status == PLAN_DONE
        and not plan.final_provisional
        and svc.is_ready(await svc.plan_steps(session, plan.id))
        and (plan.source_topic_id is not None or plan.source_chat_id is not None)
    ):
        from precursor.backend.services import step_plan_runner

        matching_final = (
            payload is None
            or payload.text is None
            or (payload.text.strip("\n") == plan.final_output)
        )
        if plan.source_topic_id is not None:
            step_plan_runner.hand_back(
                plan.source_topic_id,
                plan.title,
                reviewed_by_user=True,
                plan_id=plan.id,
                posted_message_id=message.id,
                final_version=plan.final_version if matching_final else None,
            )
        elif plan.source_chat_id is not None:
            step_plan_runner.hand_back(
                plan.source_chat_id,
                plan.title,
                reviewed_by_user=True,
                source_kind="chat",
                plan_id=plan.id,
                posted_message_id=message.id,
                final_version=plan.final_version if matching_final else None,
            )
    await publish_step_plan_changed(plan_id)
    return message


# --- steps --------------------------------------------------------------------


@steps_router.patch("/{step_id}", response_model=StepRead)
async def update_step(
    step_id: int, payload: StepUpdate, session: AsyncSession = Depends(get_session)
) -> StepRead:
    step = await svc.update_step(session, step_id, payload)
    await publish_step_plan_changed(step.plan_id)
    return await _step(session, step_id)


@steps_router.delete("/{step_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_step(step_id: int, session: AsyncSession = Depends(get_session)) -> Response:
    plan = await svc.delete_step(session, step_id)
    await publish_step_plan_changed(plan.id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@steps_router.post("/{step_id}/move", response_model=StepRead)
async def move_step(
    step_id: int, payload: StepMove, session: AsyncSession = Depends(get_session)
) -> StepRead:
    step = await svc.move_step(session, step_id, payload.parent_step_id, payload.position)
    await publish_step_plan_changed(step.plan_id)
    return await _step(session, step_id)


@steps_router.post("/{step_id}/accept", response_model=StepRead)
async def accept_step(step_id: int, session: AsyncSession = Depends(get_session)) -> StepRead:
    step = await svc.accept_step(session, step_id)
    await publish_step_plan_changed(step.plan_id)
    return await _step(session, step_id)


@steps_router.post("/{step_id}/status", response_model=StepRead)
async def set_status(
    step_id: int, payload: StepStatusUpdate, session: AsyncSession = Depends(get_session)
) -> StepRead:
    step = await svc.set_step_status(session, step_id, payload.status)
    await publish_step_plan_changed(step.plan_id)
    return await _step(session, step_id)


@steps_router.put("/{step_id}/artifact", response_model=StepRead)
async def write_artifact(
    step_id: int, payload: StepArtifactWrite, session: AsyncSession = Depends(get_session)
) -> StepRead:
    step = await svc.write_artifact(session, step_id, payload.content, author=AUTHOR_USER)
    await publish_step_plan_changed(step.plan_id)
    return await _step(session, step_id)


@steps_router.get("/{step_id}/versions", response_model=list[StepArtifactVersionRead])
async def list_versions(
    step_id: int, session: AsyncSession = Depends(get_session)
) -> list[StepArtifactVersionRead]:
    return await svc.list_versions(session, step_id)


@steps_router.post("/{step_id}/artifact/revert", response_model=StepRead)
async def revert_artifact(
    step_id: int, payload: StepArtifactRevert, session: AsyncSession = Depends(get_session)
) -> StepRead:
    step = await svc.revert_artifact(session, step_id, payload.version)
    await publish_step_plan_changed(step.plan_id)
    return await _step(session, step_id)


@steps_router.post("/{step_id}/artifact/generate", response_model=ArtifactDraftResult)
async def generate_artifact(
    step_id: int,
    payload: StepGenerateRequest | None = None,
    session: AsyncSession = Depends(get_session),
) -> ArtifactDraftResult:
    with turn_refusals():
        draft = await llm.generate_artifact(
            session, step_id, instructions=payload.instructions if payload else None
        )
    await publish_step_plan_changed(draft.step.plan_id)
    return ArtifactDraftResult(step=await _step(session, step_id), outcome=draft.outcome)


@steps_router.post("/{step_id}/assess", response_model=StepRead)
async def assess_step(step_id: int, session: AsyncSession = Depends(get_session)) -> StepRead:
    """Model self-assessment of this step's artifact."""
    step = await llm.assess_step(session, step_id)
    await publish_step_plan_changed(step.plan_id)
    return await _step(session, step_id)


@steps_router.post("/{step_id}/artifact/from-message", response_model=StepRead)
async def artifact_from_message(
    step_id: int, payload: UseMessageRequest, session: AsyncSession = Depends(get_session)
) -> StepRead:
    step = await llm.use_message_as_artifact(session, step_id, payload.message_id)
    await publish_step_plan_changed(step.plan_id)
    return await _step(session, step_id)


@steps_router.post("/{step_id}/suggest-substeps", response_model=StepPlanRead)
async def suggest_substeps(
    step_id: int,
    payload: StepGenerateRequest | None = None,
    session: AsyncSession = Depends(get_session),
) -> StepPlanRead:
    step = await svc.get_step(session, step_id)
    await llm.suggest_steps(
        session,
        step.plan_id,
        mode="substeps",
        parent_step_id=step_id,
        instructions=payload.instructions if payload else None,
    )
    await publish_step_plan_changed(step.plan_id)
    return await _plan(session, step.plan_id)


@steps_router.post("/{step_id}/chat", response_model=ChatRead)
async def step_chat(step_id: int, session: AsyncSession = Depends(get_session)) -> ChatRead:
    chat = await svc.ensure_step_chat(session, step_id)
    step = await svc.get_step(session, step_id)
    await publish_step_plan_changed(step.plan_id)
    return await to_chat_read(session, chat)

"""MCP sub-sessions (#575): spawn, drive and read conversations programmatically.

The built-in MCP server's ``sessions`` tools call these over loopback: turns
and agent runs live in this process. Writes are local-only; reads also feed the
conversation header's sub-session strip.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.db import get_session
from precursor.backend.routers.deps import require_local
from precursor.backend.schemas.sub_session import (
    SubSessionCancelled,
    SubSessionMessages,
    SubSessionSend,
    SubSessionSent,
    SubSessionSpawn,
    SubSessionStatus,
)
from precursor.backend.services.sub_sessions import budget
from precursor.backend.services.sub_sessions import spawn as spawn_service
from precursor.backend.services.sub_sessions import status as status_service
from precursor.backend.services.sub_sessions.common import (
    SubSessionError,
    SubSessionNotFound,
)

router = APIRouter(prefix="/api/sessions", tags=["sessions"])


def _refusal(exc: SubSessionError) -> HTTPException:
    code = status.HTTP_404_NOT_FOUND if isinstance(exc, SubSessionNotFound) else 409
    return HTTPException(code, str(exc))


@router.post(
    "",
    response_model=SubSessionSent,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_local)],
)
async def spawn_session(
    payload: SubSessionSpawn, session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    try:
        conv, row = await spawn_service.spawn(
            session,
            kind=payload.kind,
            prompt=payload.prompt,
            title=payload.title,
            parent_public_id=payload.parent_conversation_id,
            model=payload.model,
            role=payload.role,
            notify_parent=payload.notify_parent,
        )
    except SubSessionError as exc:
        raise _refusal(exc) from exc
    return {
        **await status_service.describe(session, conv),
        "cursor": 0,
        "tree_turns_left": await budget.left(session, row),
    }


@router.get("/{public_id}", response_model=SubSessionStatus)
async def session_status(
    public_id: str, session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    try:
        return await status_service.status(session, public_id)
    except SubSessionError as exc:
        raise _refusal(exc) from exc


@router.post(
    "/{public_id}/send", response_model=SubSessionSent, dependencies=[Depends(require_local)]
)
async def send_to_session(
    public_id: str, payload: SubSessionSend, session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    try:
        conv, row, cursor = await spawn_service.send(
            session, public_id, payload.content, notify=payload.notify
        )
    except SubSessionError as exc:
        raise _refusal(exc) from exc
    return {
        **await status_service.describe(session, conv),
        "cursor": cursor,
        "tree_turns_left": await budget.left(session, row),
    }


@router.post(
    "/{public_id}/notify", response_model=SubSessionStatus, dependencies=[Depends(require_local)]
)
async def notify_parent(
    public_id: str, session: AsyncSession = Depends(get_session)
) -> dict[str, Any]:
    """Hand the current run's outcome back to the parent after all (a wait timed out)."""
    try:
        await spawn_service.arm_notify(session, public_id)
        return await status_service.status(session, public_id)
    except SubSessionError as exc:
        raise _refusal(exc) from exc


@router.post(
    "/{public_id}/cancel",
    response_model=SubSessionCancelled,
    dependencies=[Depends(require_local)],
)
async def cancel_session(
    public_id: str,
    cascade: bool = Query(default=True),
    session: AsyncSession = Depends(get_session),
) -> SubSessionCancelled:
    try:
        cancelled = await spawn_service.cancel(session, public_id, cascade=cascade)
    except SubSessionError as exc:
        raise _refusal(exc) from exc
    return SubSessionCancelled(cancelled=cancelled)


# Full message content has no UI reader: kept off the remote tunnel.
@router.get(
    "/{public_id}/messages",
    response_model=SubSessionMessages,
    dependencies=[Depends(require_local)],
)
async def session_messages(
    public_id: str,
    since: int | None = Query(default=None, ge=0),
    limit: int = Query(default=20, ge=1, le=status_service.MAX_READ),
    session: AsyncSession = Depends(get_session),
) -> dict[str, Any]:
    try:
        return await status_service.read(session, public_id, since, limit)
    except SubSessionError as exc:
        raise _refusal(exc) from exc


@router.get("/{public_id}/children", response_model=list[SubSessionStatus])
async def session_children(
    public_id: str, session: AsyncSession = Depends(get_session)
) -> list[dict[str, Any]]:
    return await status_service.children(session, public_id)

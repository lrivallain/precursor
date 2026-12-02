"""Moving files across workspaces, and where a moved path is now (issue #557)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.db import get_session
from precursor.backend.lookups import get_or_404
from precursor.backend.models import Workspace
from precursor.backend.schemas import FileMove, FileMoveResult, ResolvedPath
from precursor.backend.services import workspace_move
from precursor.backend.services import workspace_redirects as redirects

router = APIRouter(prefix="/api/workspaces", tags=["workspaces"])


@router.get("/resolve", response_model=ResolvedPath)
async def resolve_path(
    slug: str = Query(..., min_length=1),
    path: str = Query(..., min_length=1),
    session: AsyncSession = Depends(get_session),
) -> ResolvedPath:
    found = await redirects.resolve(session, slug, path)
    ws = found.workspace
    return ResolvedPath(
        status=found.status,
        workspace_id=ws.id if ws else None,
        slug=ws.slug if ws else None,
        path=found.path,
    )


@router.post("/{workspace_id}/move", response_model=FileMoveResult)
async def move_endpoint(
    workspace_id: int, payload: FileMove, session: AsyncSession = Depends(get_session)
) -> FileMoveResult:
    src = await get_or_404(session, Workspace, workspace_id, "Workspace not found")
    dst = await get_or_404(session, Workspace, payload.target_workspace_id, "Workspace not found")
    try:
        result = await workspace_move.move(session, src, payload.path, dst, payload.target_path)
    except workspace_move.MoveError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    return FileMoveResult(
        node=result.node,
        workspace_id=result.workspace.id,
        slug=result.workspace.slug,
        moved=result.moved,
    )

"""Settings of a workspace on a folder of this machine: its backup opt-in (issue
#616) and its folder, which can move (issue #709)."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.db import get_session
from precursor.backend.lookups import get_or_404
from precursor.backend.models import Workspace
from precursor.backend.routers.deps import require_local
from precursor.backend.schemas.workspace import (
    WorkspaceFolderChange,
    WorkspaceRead,
    WorkspaceUpdate,
)
from precursor.backend.services.workspaces import WorkspaceError, relocate_folder

router = APIRouter(prefix="/api/workspaces", tags=["workspaces"])


# Whether a folder on this machine is zipped into the backup is for the person at
# this machine, not a paired phone.
@router.patch(
    "/{workspace_id}", response_model=WorkspaceRead, dependencies=[Depends(require_local)]
)
async def update_workspace(
    workspace_id: int,
    payload: WorkspaceUpdate,
    session: AsyncSession = Depends(get_session),
) -> Workspace:
    ws = await get_or_404(session, Workspace, workspace_id, "Workspace not found")
    if payload.backup_enabled is not None:
        ws.backup_enabled = payload.backup_enabled
    await session.commit()
    await session.refresh(ws)
    return ws


# Pointing a workspace at a folder of the host is for the person at this machine,
# as attaching one is.
@router.post(
    "/{workspace_id}/relocate", response_model=WorkspaceRead, dependencies=[Depends(require_local)]
)
async def change_workspace_folder(
    workspace_id: int,
    payload: WorkspaceFolderChange,
    session: AsyncSession = Depends(get_session),
) -> Workspace:
    ws = await get_or_404(session, Workspace, workspace_id, "Workspace not found")
    try:
        return await relocate_folder(session, ws, path=payload.path)
    except WorkspaceError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc

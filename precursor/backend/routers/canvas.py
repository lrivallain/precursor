"""Conversation canvases: the canvas workspace, a conversation's canvases, and
the state a canvas page saves through the SDK (``frontend/public/canvas-sdk.js``)."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.db import get_session
from precursor.backend.schemas.canvas import (
    CanvasFolderNameWrite,
    CanvasRead,
    CanvasState,
    CanvasWorkspace,
)
from precursor.backend.schemas.workspace import FileNode
from precursor.backend.services import canvas_folders, canvas_moves, canvases
from precursor.backend.services import workspace_fs as fs
from precursor.backend.services.canvases import CanvasError

router = APIRouter(prefix="/api/canvas", tags=["canvas"])


def _bad_request(exc: CanvasError) -> HTTPException:
    return HTTPException(status.HTTP_400_BAD_REQUEST, str(exc))


@router.get("/workspace", response_model=CanvasWorkspace)
async def canvas_workspace(session: AsyncSession = Depends(get_session)) -> CanvasWorkspace:
    ws = await canvases.ensure_canvas_workspace(session)
    return CanvasWorkspace(id=ws.id, slug=ws.slug)


@router.put("/folders/{folder}/name", response_model=FileNode)
async def set_folder_name(
    folder: str, payload: CanvasFolderNameWrite, session: AsyncSession = Depends(get_session)
) -> FileNode:
    """Name a canvas folder in the Files tree; ``null`` or blank goes back to its title.

    Only the display name changes: the folder keeps its id on disk.
    """
    try:
        return await canvas_folders.set_folder_name(session, folder, payload.name)
    except CanvasError as exc:
        raise _bad_request(exc) from exc


async def _state_at(session: AsyncSession, slug: str, path: str) -> tuple[Path, str]:
    if canvases.kind_for(path) is None:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Not a canvas path")
    where = await canvas_moves.state_location(session, slug, path)
    if where is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Canvas not found")
    return where


@router.get("/state", response_model=CanvasState)
async def read_state_at(
    slug: str = Query(..., min_length=1),
    path: str = Query(..., min_length=1),
    session: AsyncSession = Depends(get_session),
) -> CanvasState:
    """The state a canvas saved, by where the canvas is (any workspace; a moved
    canvas is followed)."""
    try:
        return CanvasState(state=canvases.read_state_at(*await _state_at(session, slug, path)))
    except fs.UnsafePathError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc


@router.put("/state", response_model=CanvasState)
async def write_state_at(
    payload: CanvasState,
    slug: str = Query(..., min_length=1),
    path: str = Query(..., min_length=1),
    session: AsyncSession = Depends(get_session),
) -> CanvasState:
    try:
        canvases.write_state_at(*await _state_at(session, slug, path), payload.state)
    except CanvasError as exc:
        raise _bad_request(exc) from exc
    except fs.UnsafePathError as exc:
        raise HTTPException(status.HTTP_400_BAD_REQUEST, str(exc)) from exc
    return payload


@router.get("/{conversation_id}", response_model=list[CanvasRead])
async def list_canvases(conversation_id: str) -> list[CanvasRead]:
    try:
        found = canvases.list_canvases(conversation_id)
    except CanvasError as exc:
        raise _bad_request(exc) from exc
    return [
        CanvasRead(name=c.name, kind=c.kind, path=c.path, bytes=c.bytes, updated_at=c.updated_at)
        for c in found
    ]


@router.get("/{conversation_id}/{name}/state", response_model=CanvasState)
async def read_canvas_state(
    conversation_id: str, name: str, session: AsyncSession = Depends(get_session)
) -> CanvasState:
    try:
        where = await canvas_moves.state_of(
            session, canvases.check_conversation_id(conversation_id), name
        )
    except CanvasError as exc:
        raise _bad_request(exc) from exc
    return CanvasState(state=canvases.read_state_at(*where) if where else None)


@router.put("/{conversation_id}/{name}/state", response_model=CanvasState)
async def write_canvas_state(
    conversation_id: str,
    name: str,
    payload: CanvasState,
    session: AsyncSession = Depends(get_session),
) -> CanvasState:
    try:
        where = await canvas_moves.state_of(
            session, canvases.check_conversation_id(conversation_id), name
        )
        if where is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Canvas not found")
        canvases.write_state_at(*where, payload.state)
    except CanvasError as exc:
        raise _bad_request(exc) from exc
    return payload

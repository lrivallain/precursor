"""Conversation canvas tools: draw visuals a conversation shows inline.

Every canvas lives in the built-in ``canvas`` workspace under the
conversation's folder (``services/canvases.py``). A write returns the workspace
link, so the turn engine attaches the canvas to the conversation as an
artifact, and the ``embed`` block the reply pastes to show it.
"""

from __future__ import annotations

from typing import Any, Literal

from precursor.backend.config import CANVAS_WORKSPACE_SLUG
from precursor.backend.db import SessionLocal
from precursor.backend.services import canvas_moves, canvases, skills
from precursor.backend.services.canvases import CanvasError
from precursor.backend.services.mcp.precursor_tools._core import _GATED, _section_enabled, mcp
from precursor.backend.services.mcp.workspace_links import with_open_link

_SECTION = "canvas"


async def _gate() -> dict[str, Any] | None:
    if not await _section_enabled(_SECTION):
        return {"error": _GATED.format(section=_SECTION)}
    return None


async def _conversation(conversation_id: str) -> str:
    conversation_id = canvases.check_conversation_id(conversation_id)
    async with SessionLocal() as session:
        if not await canvases.conversation_exists(session, conversation_id):
            raise CanvasError(f"No conversation with id {conversation_id}.")
        await canvases.ensure_canvas_workspace(session)
    return conversation_id


def _written(info: canvases.CanvasInfo, created: bool) -> dict[str, Any]:
    result = {**info.as_dict(), "written": True, "created": created}
    return with_open_link(result, CANVAS_WORKSPACE_SLUG, info.path)


async def _moved(conversation_id: str, name: str) -> canvas_moves.MovedCanvas | None:
    """The canvas ``name`` of this conversation, when it was moved to another workspace."""
    async with SessionLocal() as session:
        return await canvas_moves.locate(session, conversation_id, name)


async def _read_moved(moved: canvas_moves.MovedCanvas) -> dict[str, Any]:
    # Now an ordinary workspace file: the workspace read gate applies, not the canvas one.
    if not await _section_enabled("workspaces", strict=True):
        return {"error": _GATED.format(section="workspaces")}
    return {**moved.as_dict(), "content": canvas_moves.read_moved(moved)}


def _refuse_moved(moved: canvas_moves.MovedCanvas) -> dict[str, Any]:
    """Writes to a moved canvas go through the workspace tools: their gate,
    their approval and their protection of definition files apply."""
    return {
        **moved.as_dict(),
        "error": (
            f"{moved.name!r} was moved to the {moved.workspace.slug!r} workspace "
            f"({moved.path}). Change it there with write_workspace_file "
            f"(workspace_id {moved.workspace.id}); its embed block stays the same."
        ),
    }


@mcp.tool()
async def canvas_guide() -> dict[str, Any]:
    """How to make a good canvas: which kind to pick, the rules each kind follows,
    and the `window.precursor` SDK an HTML canvas can use. Read it once before
    your first canvas in a conversation."""
    if (gated := await _gate()) is not None:
        return gated
    return {"guide": skills.builtin_instructions("canvas")}


@mcp.tool()
async def list_canvases(conversation_id: str) -> dict[str, Any]:
    """List a conversation's canvases (name, kind, path, size, embed block)."""
    if (gated := await _gate()) is not None:
        return gated
    try:
        conversation_id = canvases.check_conversation_id(conversation_id)
        listed = [c.as_dict() for c in canvases.list_canvases(conversation_id)]
        async with SessionLocal() as session:
            moved = await canvas_moves.moved_canvases(session, conversation_id)
        return {"canvases": listed + [m.as_dict() for m in moved]}
    except CanvasError as exc:
        return {"error": str(exc)}


@mcp.tool()
async def read_canvas(conversation_id: str, name: str) -> dict[str, Any]:
    """Read one canvas's source, to change it with edit_canvas or write_canvas."""
    if (gated := await _gate()) is not None:
        return gated
    try:
        conversation_id = canvases.check_conversation_id(conversation_id)
        info = canvases.find_canvas(conversation_id, name)
        if info is not None:
            return {**info.as_dict(), "content": canvases.read_canvas(info)}
        moved = await _moved(conversation_id, name)
        if moved is None:
            return {"error": f"No canvas named {name!r} in this conversation."}
        return await _read_moved(moved)
    except CanvasError as exc:
        return {"error": str(exc)}


@mcp.tool()
async def write_canvas(
    conversation_id: str,
    name: str,
    kind: Literal["html", "drawio", "mermaid", "svg"],
    content: str,
) -> dict[str, Any]:
    """Create or replace a canvas in this conversation.

    kind: "html" (a self-contained interactive page: simulations, animations,
    charts, explorable explanations), "drawio" (draw.io / mxGraph XML for
    architecture diagrams the user can edit), "mermaid" (flowcharts, sequences,
    states, timelines) or "svg" (a static illustration). ``name`` is a short
    label; the same name replaces the canvas. Paste the returned ``embed``
    block into your reply to show it.
    """
    if (gated := await _gate()) is not None:
        return gated
    try:
        conversation_id = await _conversation(conversation_id)
        created = canvases.find_canvas(conversation_id, name) is None
        moved = await _moved(conversation_id, name) if created else None
        if moved is not None:
            return _refuse_moved(moved)
        info = canvases.write_canvas(conversation_id, name, kind, content)
    except CanvasError as exc:
        return {"error": str(exc)}
    return _written(info, created)


@mcp.tool()
async def edit_canvas(
    conversation_id: str, name: str, edits: list[dict[str, str]]
) -> dict[str, Any]:
    """Change part of a canvas without rewriting it.

    ``edits`` is a list of ``{"find": ..., "replace": ...}`` applied in order;
    each ``find`` must match exactly once in the current source (read_canvas).
    """
    if (gated := await _gate()) is not None:
        return gated
    try:
        conversation_id = await _conversation(conversation_id)
        info = canvases.find_canvas(conversation_id, name)
        if info is None:
            moved = await _moved(conversation_id, name)
            if moved is None:
                return {"error": f"No canvas named {name!r} in this conversation."}
            return _refuse_moved(moved)
        content = canvases.apply_edits(canvases.read_canvas(info), edits)
        info = canvases.write_canvas(conversation_id, info.name, info.kind, content)
    except CanvasError as exc:
        return {"error": str(exc)}
    return _written(info, False)

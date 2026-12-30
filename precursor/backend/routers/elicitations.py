"""MCP elicitations waiting for the user, and their answers.

A server asked something during a tool call (``services/elicitations.py``):
the windows list what waits and one of them answers. The first answer wins.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from precursor.backend.schemas.elicitation import (
    ElicitationAnswer,
    ElicitationAnswered,
    ElicitationRead,
)
from precursor.backend.services import elicitations
from precursor.backend.services.events import publish_elicitation_changed

router = APIRouter(prefix="/api/elicitations", tags=["elicitations"])


@router.get("", response_model=list[ElicitationRead])
async def list_elicitations() -> list[ElicitationRead]:
    return [item.read() for item in elicitations.pending()]


@router.post("/{elicitation_id}", response_model=ElicitationAnswered)
async def answer_elicitation(
    elicitation_id: str, payload: ElicitationAnswer
) -> ElicitationAnswered:
    try:
        item = elicitations.answer(elicitation_id, payload.action, payload.content)
    except KeyError:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This request has ended.") from None
    except elicitations.AlreadyAnswered:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "This request was already answered."
        ) from None
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from None
    owner = item.owner
    await publish_elicitation_changed(
        topic_id=owner.container_id if owner.kind == "topic" else None,
        chat_id=owner.container_id if owner.kind == "chat" else None,
    )
    return ElicitationAnswered(id=item.id, action=payload.action)

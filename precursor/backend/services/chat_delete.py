"""Delete a chat for good: its messages, step-plan links and canvases with it."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.models import Chat
from precursor.backend.services import canvas_moves, canvases, step_plans
from precursor.backend.services.events import publish_step_plan_changed, publish_topic_changed


async def delete_chat(session: AsyncSession, chat: Chat) -> None:
    """Delete ``chat`` and commit, along with anything else pending in ``session``."""
    parent_topic_id = chat.parent_topic_id
    detached_plans = await step_plans.detach_chat(session, chat.id)
    public_id = chat.public_id
    await session.delete(chat)
    await session.commit()
    canvases.remove_conversation_canvases(public_id)
    await canvas_moves.forget_conversation(session, public_id)
    for plan_id in detached_plans:
        await publish_step_plan_changed(plan_id)
    if parent_topic_id is not None:
        await publish_topic_changed(parent_topic_id)

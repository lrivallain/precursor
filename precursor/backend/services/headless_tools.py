"""The tools of Precursor's own MCP server a headless turn keeps.

One rule for a turn started programmatically (``turn.run_container_turn``) and
for the same turn resumed headless after it parked on an approval (a plugin's
``resume_assistant``, an unattended approval that expired): the resumed turn
keeps the tools the parked one had (#677).
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.models import Chat, ToolApproval, Topic
from precursor.backend.services.mcp.server import TOOL_SECTIONS
from precursor.backend.services.sub_sessions import status as sub_session_status
from precursor.backend.services.workspaces import HEADLESS_PRECURSOR_TOOLS

SKILL_READ_TOOLS = frozenset({"list_skills", "get_skill"})
SESSION_TOOLS = frozenset(name for name, section in TOOL_SECTIONS.items() if section == "sessions")


async def precursor_tools(
    session: AsyncSession, container: Topic | Chat, *, sub_session: bool = False
) -> frozenset[str]:
    """The tools of Precursor's own MCP server a programmatically-driven turn keeps.

    Never the whole server: a scheduler or ``post_message`` turn that could call
    ``post_message`` would recurse. The workspace file tools and the canvas
    tools stay (``HEADLESS_PRECURSOR_TOOLS``): they only touch files, so every
    headless turn may draw or update its conversation's canvases (#669). A turn
    the sub-session runner started
    keeps the sub-session tools when its conversation is a child under the
    depth limit, or a parent handed back its children's results: delegation is
    bounded by its own limits (``services/sub_sessions``). Scheduled, wakeup
    and ``post_message`` turns never get them.
    """
    allowed = HEADLESS_PRECURSOR_TOOLS
    if isinstance(container, Chat) and (container.step_id or container.step_plan_id):
        # A step draft must be able to load the skill its step names.
        allowed |= SKILL_READ_TOOLS
    if sub_session and await sub_session_status.may_drive(session, container.public_id):
        allowed |= SESSION_TOOLS
    return allowed


async def resumed_precursor_tools(
    session: AsyncSession, container: Topic | Chat, decided: Sequence[ToolApproval]
) -> frozenset[str]:
    """What a headless resume of the turn parked on ``decided`` keeps: what that turn had.

    The approvals note whether their turn had the sub-session tools
    (``approvals.record_pending``). An unattended topic doesn't move on from a
    parked turn, so ``decided`` can hold the calls of several: the resume
    continues the latest one, and settles them all with its set (an earlier
    runner turn's approved sub-session call then finds no such tool).
    """
    latest = max(decided, key=lambda row: row.id, default=None)
    had = latest is not None and latest.session_tools
    return await precursor_tools(session, container, sub_session=had)

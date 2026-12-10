"""Pin the arguments of Precursor's own tools to the conversation running the turn.

The tool loop rewrites a call's arguments before it is persisted, approval-gated
or run, so the model can't act on another conversation's behalf: plans are
created and run in this conversation, and a sub-session's parent is this
conversation. The model's own turn is still replayed as it wrote it (Claude
rejects a signed turn whose blocks were edited); only the call that runs, the
stored transcript and a parked approval carry the pinned arguments.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from precursor.backend.db import SessionLocal
from precursor.backend.models import Chat, Topic
from precursor.backend.services.approvals import ContainerKind

_PLAN_TOOLS = frozenset(
    {
        ("precursor", "create_step_plan"),
        ("precursor", "amend_step_plan"),
        ("precursor", "run_step_plan"),
        ("precursor", "pause_step_plan"),
    }
)
_SPAWN = ("precursor", "spawn_session")
_LIST_CHILDREN = ("precursor", "list_sub_sessions")


@dataclass(frozen=True, slots=True)
class TurnCaller:
    """The chat or topic a turn runs in, by the public id it had when the turn began.

    Read once, up front, never by numeric id afterwards: if the conversation is
    deleted mid-turn, SQLite may hand its id to the next one created, and a
    spawn must not land under that stranger.
    """

    kind: ContainerKind
    container_id: int
    public_id: str | None

    @classmethod
    async def capture(cls, kind: ContainerKind, container_id: int) -> TurnCaller:
        async with SessionLocal() as session:
            row: Topic | Chat | None
            if kind == "topic":
                row = await session.get(Topic, container_id)
            else:
                row = await session.get(Chat, container_id)
        return cls(kind, container_id, row.public_id if row is not None else None)


def _args(call: Any) -> dict[str, Any] | None:
    try:
        args = json.loads(call.arguments or "{}")
    except (TypeError, ValueError):
        return None
    return args if isinstance(args, dict) else None


def ground_plan_calls(
    calls: list[Any],
    tool_to_server: dict[str, tuple[str, str]],
    source: tuple[ContainerKind, int, int] | None,
) -> None:
    """Pin delegation tools to the conversation that is running this turn.

    A model must not create, amend, run or pause plans of another conversation.
    """
    if source is None:
        return
    kind, container_id, message_id = source
    other = "chat_id" if kind == "topic" else "topic_id"
    for call in calls:
        target = tool_to_server.get(call.name)
        if target not in _PLAN_TOOLS or (args := _args(call)) is None:
            continue
        args[f"{kind}_id"] = container_id
        args.pop(other, None)
        if target is not None and target[1] in ("create_step_plan", "amend_step_plan"):
            args["source_message_id"] = message_id
        call.arguments = json.dumps(args, ensure_ascii=False)


def ground_session_calls(
    calls: list[Any], tool_to_server: dict[str, tuple[str, str]], caller: TurnCaller | None
) -> None:
    """A sub-session spawned in this turn is this conversation's child, whatever
    parent the model named: a child can't start a tree of its own or reset its
    depth by naming an ancestor. Listing children defaults to this conversation's."""
    if caller is None:
        return
    for call in calls:
        target = tool_to_server.get(call.name)
        if target not in (_SPAWN, _LIST_CHILDREN) or (args := _args(call)) is None:
            continue
        if target == _LIST_CHILDREN and args.get("parent_conversation_id"):
            continue
        # Gone before the turn began: a marker the tools refuse, never the model's pick.
        args["parent_conversation_id"] = caller.public_id or "deleted-conversation"
        call.arguments = json.dumps(args, ensure_ascii=False)


def ground_calls(
    calls: list[Any],
    tool_to_server: dict[str, tuple[str, str]],
    *,
    source_message: tuple[ContainerKind, int, int] | None,
    caller: TurnCaller | None,
) -> None:
    ground_plan_calls(calls, tool_to_server, source_message)
    ground_session_calls(calls, tool_to_server, caller)

"""MCP sub-session schemas (#575): spawn, drive and read a conversation from another."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from precursor.backend.schemas.schedule import UtcDateTime

SubSessionKind = Literal["topic", "chat", "agent"]
SubSessionStatusValue = Literal[
    "queued", "running", "needs_approval", "blocked", "failed", "cancelled", "idle"
]


class SubSessionRef(BaseModel):
    """A conversation by its public id, with what a user recognises it by."""

    conversation_id: str
    kind: SubSessionKind
    title: str
    url: str


class SubSessionStatus(SubSessionRef):
    status: SubSessionStatusValue
    # How the last run ended once at rest: "idle" | "failed" | "blocked" | "cancelled".
    outcome: str | None = None
    # Cursor of the newest message (an agent: event); read after it for new ones.
    last_message_id: int = 0
    # 0 for a conversation nobody spawned, 1 for a direct child, and so on.
    depth: int = 0
    parent: SubSessionRef | None = None
    children: int = 0
    created_at: UtcDateTime | None = None
    # Turns its sub-session tree (or the tree it is the root of) may still start
    # (sub_sessions_max_tree_turns); null outside a tree.
    tree_turns_left: int | None = None


class SubSessionSent(SubSessionStatus):
    # Read from here (``/messages?since=``) for the answer to what was just sent.
    cursor: int = 0


class ChatStart(BaseModel):
    """A new chat on a prompt (the quick prompt bar), its turn run in the background."""

    prompt: str = Field(min_length=1)


class SubSessionSpawn(BaseModel):
    kind: SubSessionKind
    prompt: str = Field(min_length=1)
    title: str | None = Field(default=None, max_length=200)
    # The spawning conversation; omitted by an external MCP host.
    parent_conversation_id: str | None = None
    # Agents only: the model the agent runs on.
    model: str | None = None
    role: str | None = None
    # Wake the parent with the outcome once the child rests.
    notify_parent: bool = True


class SubSessionSend(BaseModel):
    content: str = Field(min_length=1)
    notify: bool = True


class SubSessionMessage(BaseModel):
    id: int
    role: Literal["user", "assistant"]
    content: str
    at: str | None = None


class SubSessionMessages(SubSessionRef):
    messages: list[SubSessionMessage]
    next_cursor: int


class SubSessionCancelled(BaseModel):
    cancelled: list[str]

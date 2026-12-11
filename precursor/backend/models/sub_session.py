"""SubSession model: a conversation spawned by another one through MCP.

A model delegates by spawning a topic, chat or agent (``services/sub_sessions``).
The row links the child to its parent and carries what the hand-back needs: the
child's first prompt while it waits for a slot, its outcome, and whether the
parent has been told.

Ends are public ids, not foreign keys: a parent and its child may be of
different kinds (a chat spawning an agent). A row whose conversation is gone is
skipped on read and swept by the ticker.
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from precursor.backend.models.base import Base, TimestampMixin


class SubSession(Base, TimestampMixin):
    __tablename__ = "sub_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    child_public_id: Mapped[str] = mapped_column(String(36), nullable=False, unique=True)
    # "topic" | "chat" | "agent"
    child_kind: Mapped[str] = mapped_column(String(8), nullable=False)
    # Null when an external MCP host spawned it: nobody to hand back to.
    parent_public_id: Mapped[str | None] = mapped_column(String(36), nullable=True, index=True)
    parent_kind: Mapped[str | None] = mapped_column(String(8), nullable=True)
    # The top of the tree (cascade cancel); the child itself when it has no parent.
    root_public_id: Mapped[str] = mapped_column(String(36), nullable=False, index=True)
    # 1 for a direct child of a conversation that was not itself spawned.
    depth: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    notify_parent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    # "queued" (waits for a slot) | "started" | "done"
    state: Mapped[str] = mapped_column(String(10), nullable=False, default="queued", index=True)
    # The first prompt, kept until the child starts (queued spawns).
    prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    # How the child's last run ended: "idle" | "failed" | "cancelled".
    outcome: Mapped[str | None] = mapped_column(String(12), nullable=True)
    # null (nothing to hand back yet) | "pending" | "approval" | "sent" | "delivered" | "skipped".
    # A chat or topic parent's turn on its delivered reports is owed until it ends
    # (a PendingTurn); an agent parent's reports are "sent" until its run takes them.
    handback_status: Mapped[str | None] = mapped_column(String(10), nullable=True, index=True)
    # The parent was told once that the child waits for an approval.
    approval_notified: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    # Turns the sub-session tools started in this child (its spawn, each send),
    # summed over the tree against sub_sessions_max_tree_turns. Report turns aren't counted.
    turns: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

"""PendingTurn model: a headless turn Precursor owes a conversation (#587).

A starter that consumes a trigger (a wakeup, a sub-session's report) stores the
turn's user message and this row in the same commit, then runs the turn from
the stored message; the row is deleted when the turn ends. One left behind by
a stop is recovered (``services/durable_turns``): run again if nothing answered
its message, otherwise dropped.
"""

from __future__ import annotations

from sqlalchemy import Index, Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from precursor.backend.models.base import Base, TimestampMixin


class PendingTurn(Base, TimestampMixin):
    __tablename__ = "pending_turns"
    __table_args__ = (
        Index("ix_pending_turns_container", "kind", "container_id"),
        Index("ix_pending_turns_source", "source", "ref"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    # "topic" | "chat"
    kind: Mapped[str] = mapped_column(String(8), nullable=False)
    container_id: Mapped[int] = mapped_column(Integer, nullable=False)
    # The stored user message the turn runs from.
    user_message_id: Mapped[int] = mapped_column(Integer, nullable=False)
    # Its public id: a deleted message's id can be reused by another one.
    message_public_id: Mapped[str] = mapped_column(String(64), nullable=False)
    # Who owes it: "sub_session" (a parent's turn on its children's reports).
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    # The source's own key (the parent's public id for "sub_session").
    ref: Mapped[str | None] = mapped_column(String(36), nullable=True)

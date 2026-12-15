"""Message model — a single turn in a topic or chat conversation."""

from __future__ import annotations

import enum
from datetime import datetime
from typing import TYPE_CHECKING
from uuid import uuid4

from sqlalchemy import CheckConstraint, DateTime, Enum, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from precursor.backend.models.base import Base, TimestampMixin

if TYPE_CHECKING:
    from precursor.backend.models.agent_session import AgentSession
    from precursor.backend.models.attachment import Attachment
    from precursor.backend.models.chat import Chat
    from precursor.backend.models.topic import Topic


class MessageRole(str, enum.Enum):  # noqa: UP042 - StrEnum would change str() semantics relied on elsewhere
    USER = "user"
    ASSISTANT = "assistant"
    SYSTEM = "system"
    TOOL = "tool"


# ``Message.kind`` for a context-compaction summary row (see services/compaction.py).
MESSAGE_KIND_COMPACTION = "compaction"
MESSAGE_KIND_STEP_AUTOMATION = "step_automation"
MESSAGE_KIND_STEP_USER_REQUEST = "step_user_request"

# A plugin's own kinds are namespaced (``<plugin>.<name>``, e.g. ``jarvis.voice``);
# core's never contain the separator, so the two can't collide.
PLUGIN_KIND_SEPARATOR = "."


def is_plugin_kind(kind: str | None) -> bool:
    return kind is not None and PLUGIN_KIND_SEPARATOR in kind


def opens_turn(role: MessageRole, kind: str | None) -> bool:
    """Whether a row is a prompt that starts a turn (timeline, rewind).

    A plugin-kind user row is a line someone said, so it counts like a plain one.
    """
    return role == MessageRole.USER and (
        kind in (None, MESSAGE_KIND_STEP_AUTOMATION, MESSAGE_KIND_STEP_USER_REQUEST)
        or is_plugin_kind(kind)
    )


class Message(Base, TimestampMixin):
    __tablename__ = "messages"
    __table_args__ = (
        # Ensure exactly one of topic_id or chat_id is set (app-layer enforces this too).
        CheckConstraint(
            "(topic_id IS NOT NULL AND chat_id IS NULL) OR (topic_id IS NULL AND chat_id IS NOT NULL)",
            name="ck_message_container",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    public_id: Mapped[str] = mapped_column(
        String(64), unique=True, index=True, nullable=False, default=lambda: str(uuid4())
    )
    topic_id: Mapped[int | None] = mapped_column(
        ForeignKey("topics.id", ondelete="CASCADE"), index=True, nullable=True
    )
    chat_id: Mapped[int | None] = mapped_column(
        ForeignKey("chats.id", ondelete="CASCADE"), index=True, nullable=True
    )
    role: Mapped[MessageRole] = mapped_column(
        Enum(MessageRole, name="message_role"), nullable=False
    )
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")

    # Set on the first user edit of an assistant reply: the answer as the model
    # produced it, so the edit can be undone. ``content`` holds the edited text,
    # which is what the model sees on later turns. Cleared on restore.
    original_content: Mapped[str | None] = mapped_column(Text, nullable=True)
    edited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # For assistant turns: the model's thinking for this round, as the provider
    # streamed it (usually a summary). Display-only — history sent back to the
    # model never includes it. NULL when the model didn't surface any.
    reasoning: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Set when this message was posted into the container by an Agents-mode
    # session (the prompt + answer of an agent exchange). Lets the UI render an
    # "agent exchange" badge with a deep link back to /agents/{id}. SET NULL on
    # agent deletion so the exchange text survives but the link disappears.
    agent_session_id: Mapped[int | None] = mapped_column(
        ForeignKey("agent_sessions.id", ondelete="SET NULL"), index=True, nullable=True
    )

    # Marks a special row or the origin of a Step-by-Step drafting prompt.
    # ``"compaction"`` replaces earlier model context with its summary.
    kind: Mapped[str | None] = mapped_column(String(32), nullable=True)

    # Optional serialized tool-call payload (JSON string) for assistant turns.
    tool_calls: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Optional JSON array of suggested follow-up replies the model offered at the
    # end of an assistant turn (parsed out of a trailing ``suggest`` block). NULL
    # for turns without suggestions and for non-assistant roles. The UI renders
    # these as clickable chips that send the chosen text as the next user turn.
    suggestions: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Token usage reported by the provider for the round-trip that produced
    # this assistant message (NULL for user/tool/system turns and for runs
    # against providers that don't surface usage).
    prompt_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    completion_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)

    # The LLM model id that produced this assistant turn (NULL for user/tool/
    # system turns and for assistant turns persisted before this was tracked).
    model: Mapped[str | None] = mapped_column(Text, nullable=True)
    # The provider id that served it (a cross-provider preset can differ per turn).
    provider: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Wall-clock time in milliseconds the provider took to produce this
    # assistant turn, end to end including any tool rounds (NULL when not an
    # LLM-generated answer, e.g. user/tool/system or an interrupted turn).
    elapsed_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)

    topic: Mapped[Topic | None] = relationship("Topic", back_populates="messages")
    # Explicit: Chat.parent_message_id is a second FK path between the tables.
    chat: Mapped[Chat | None] = relationship(
        "Chat", back_populates="messages", foreign_keys=[chat_id]
    )
    # Read-only link to the agent that posted this exchange, eager-loaded so the
    # UI can surface the agent's public (UUID) id for deep links / the /agent
    # command without an extra round-trip. We only ever write the FK column.
    agent_session: Mapped[AgentSession | None] = relationship(
        "AgentSession", lazy="selectin", viewonly=True
    )
    attachments: Mapped[list[Attachment]] = relationship(
        "Attachment",
        back_populates="message",
        cascade="all, delete-orphan",
        order_by="Attachment.id",
    )

    @property
    def agent_session_public_id(self) -> str | None:
        """The linked agent's public (UUID) id, or ``None`` when unlinked."""
        return self.agent_session.public_id if self.agent_session else None

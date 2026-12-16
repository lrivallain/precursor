"""The conversations a plugin names (``ConversationRef``) and how they resolve.

A plugin's lines, turns and approvals can land in any topic or chat (a voice
session started from the conversation the user works in), named by the
``ConversationRef`` the other helpers hand out, or by a bare chat id, the form
they took when a plugin could only talk in chats of its own.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.models import Chat, Topic
from precursor.backend.schemas.conversation_llm import ConversationLLMSelection
from precursor.backend.services.links import app_base_url
from precursor.backend.services.message_links import discussion_path

ConversationKind = Literal["topic", "chat", "agent"]
#: The conversations a plugin's lines and turns can land in.
TurnKind = Literal["topic", "chat"]
SpokenRole = Literal["user", "assistant"]


class PluginConversationError(Exception):
    """A refusal to show the user as is (limits, Agents mode off, bad input)."""


@dataclass(frozen=True)
class ConversationRef:
    kind: ConversationKind
    id: int
    public_id: str
    title: str
    url: str


#: A topic or chat, or a chat by its id.
Conversation = ConversationRef | int


@dataclass(frozen=True)
class ChatLine:
    role: SpokenRole
    content: str
    #: The line's message kind (a plugin's ``"jarvis.delegated"``, say), else None.
    kind: str | None = None


def conversation_ref(kind: ConversationKind, row: Topic | Chat) -> ConversationRef:
    return ConversationRef(
        kind=kind,
        id=row.id,
        public_id=row.public_id,
        title=row.title,
        url=app_base_url() + discussion_path(kind, row.public_id),
    )


def chat_id_alias[**P, R](fn: Callable[P, R]) -> Callable[P, R]:
    """Let ``fn``'s ``conversation`` argument still be passed as ``chat_id=``,
    its name when a plugin could only talk in chats of its own."""

    @functools.wraps(fn)
    def accepting(*args: P.args, **kwargs: P.kwargs) -> R:
        if "chat_id" in kwargs:
            if "conversation" in kwargs:
                raise TypeError(f"{fn.__name__}() got both chat_id and conversation")
            kwargs["conversation"] = kwargs.pop("chat_id")
        return fn(*args, **kwargs)

    return accepting


def target_of(conversation: Conversation) -> tuple[TurnKind, int]:
    """The topic or chat ``conversation`` names (an agent is refused)."""
    if isinstance(conversation, ConversationRef):
        if conversation.kind == "agent":
            raise PluginConversationError("Only a topic or a chat can take this, not an agent.")
        return conversation.kind, conversation.id
    if isinstance(conversation, int) and not isinstance(conversation, bool):
        return "chat", conversation
    raise PluginConversationError("A conversation is a ConversationRef or a chat id.")


async def load_target(session: AsyncSession, conversation: Conversation) -> Topic | Chat:
    """The topic or chat row ``conversation`` names, else :class:`PluginConversationError`.

    A ``ConversationRef`` must still name the same row (its public id): SQLite
    reuses a deleted row's integer id, and a reference kept since must not land
    in a conversation created after.
    """
    kind, container_id = target_of(conversation)
    row: Topic | Chat | None = (
        await session.get(Topic, container_id)
        if kind == "topic"
        else await session.get(Chat, container_id)
    )
    if row is None or (
        isinstance(conversation, ConversationRef) and row.public_id != conversation.public_id
    ):
        raise PluginConversationError(f"{kind} not found")
    return row


async def turn_model(
    session: AsyncSession, model: ConversationLLMSelection | Mapping[str, Any] | None
) -> ConversationLLMSelection | None:
    """``model`` checked as a conversation's model selection (a provider and
    model, or a preset category, and the effort); ``None`` when not given."""
    if model is None:
        return None
    # deferred: conversation_llm imports the LLM providers
    from precursor.backend.services.conversation_llm import validate_selection
    from precursor.backend.services.llm import ProviderConfigurationError

    try:
        selection = ConversationLLMSelection.model_validate(model)
        await validate_selection(session, selection)
    except ValidationError as exc:
        problems = "; ".join(str(e["msg"]) for e in exc.errors())
        raise PluginConversationError(f"Not a model selection: {problems}.") from exc
    except ProviderConfigurationError as exc:
        raise PluginConversationError(str(exc)) from exc
    return selection

"""Schemas for MCP elicitations: a server asking the user during a tool call.

See ``services/elicitations.py`` (the pending requests) and
``services/mcp/elicitation.py`` (the MCP client side).
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from precursor.backend.schemas.schedule import UtcDateTime

ElicitationAction = Literal["accept", "decline", "cancel"]
# ``request``: the server asks during a call (form or URL). ``required``: a call
# failed with "URL elicitation required" and is retried once the user is done.
ElicitationKind = Literal["request", "required"]
FieldType = Literal["string", "number", "integer", "boolean", "enum", "multi_enum"]
StringFormat = Literal["email", "uri", "date", "date-time"]
FieldValue = str | int | float | bool | list[str] | None


class ElicitationOption(BaseModel):
    """One choice of an enum field."""

    value: str
    title: str


class ElicitationField(BaseModel):
    """One field of a form, read from the server's flat JSON schema."""

    name: str
    type: FieldType
    title: str
    description: str | None = None
    required: bool = False
    default: FieldValue = None
    format: StringFormat | None = None
    min_length: int | None = None
    max_length: int | None = None
    minimum: float | None = None
    maximum: float | None = None
    options: list[ElicitationOption] = Field(default_factory=list)
    min_items: int | None = None
    max_items: int | None = None


class ElicitationRead(BaseModel):
    """A request waiting for the user, shown as a card in its conversation."""

    id: str
    kind: ElicitationKind
    mode: Literal["form", "url"]
    topic_id: int | None = None
    chat_id: int | None = None
    server: str
    tool: str | None = None
    message: str
    fields: list[ElicitationField] = Field(default_factory=list)
    url: str | None = None
    url_host: str | None = None
    created_at: UtcDateTime
    expires_at: UtcDateTime


class ElicitationAnswer(BaseModel):
    """The user's answer; ``content`` only with ``accept`` on a form."""

    action: ElicitationAction
    content: dict[str, FieldValue] | None = None


class ElicitationAnswered(BaseModel):
    id: str
    action: ElicitationAction

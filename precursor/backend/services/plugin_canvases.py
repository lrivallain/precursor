"""Text generation and canvases a plugin can use (``plugin_api``).

A plugin that wants a visual next to its answer (a voice assistant showing a
chart while it speaks, say) writes it as an ordinary conversation canvas: the
same file, the same ``/raw`` route and the same ```canvas fence a chat turn
uses, so the visual also shows in the conversation itself. Producing the HTML
is a one-shot call to the app's own model, so the plugin needs no provider of
its own.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote

from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.config import CANVAS_WORKSPACE_SLUG
from precursor.backend.services import canvas_moves, canvases, skills
from precursor.backend.services.llm.one_shot import LLMCallFailed, complete_once

__all__ = [
    "CanvasRef",
    "LLMCallFailed",
    "canvas_guide",
    "generate_text",
    "write_html_canvas",
]


@dataclass(frozen=True)
class CanvasRef:
    name: str
    #: Path in the canvas workspace, the body of a ```canvas fence.
    path: str
    #: The ```canvas block that shows it in a message.
    embed: str
    #: Where the browser loads it (same origin), for an iframe.
    url: str


async def generate_text(
    session: AsyncSession, *, system: str, prompt: str, usage_source: str
) -> str:
    """One tool-less completion with the app's chat model; ``LLMCallFailed`` on error.

    ``usage_source`` labels the tokens in the usage statistics (e.g. ``"jarvis"``).
    """
    result = await complete_once(session, system=system, user=prompt, usage_source=usage_source)
    return result.text


def canvas_guide() -> str:
    """How a good HTML canvas is made (theme variables, SDK, sizing), for a prompt."""
    return skills.builtin_instructions("canvas")


async def write_html_canvas(
    session: AsyncSession, conversation_public_id: str, name: str, html: str
) -> CanvasRef:
    """Create or replace an HTML canvas of a topic or chat.

    May commit ``session`` (the first time, when it creates the canvas workspace).

    Raises ``canvases.CanvasError`` (re-exported as ``CanvasError``) for a
    malformed or unknown conversation id, a bad name or size, or a canvas the
    user moved to another workspace (it is no longer the conversation's to rewrite).
    """
    conversation_public_id = canvases.check_conversation_id(conversation_public_id)
    if not await canvases.conversation_exists(session, conversation_public_id):
        raise canvases.CanvasError(f"No conversation with id {conversation_public_id}.")
    if (moved := await canvas_moves.locate(session, conversation_public_id, name)) is not None:
        raise canvases.CanvasError(
            f"{moved.name!r} was moved to the {moved.workspace.slug!r} workspace ({moved.path})."
        )
    await canvases.ensure_canvas_workspace(session)
    info = canvases.write_canvas(conversation_public_id, name, "html", html)
    url = "/raw/" + "/".join(quote(p) for p in [CANVAS_WORKSPACE_SLUG, *info.path.split("/")])
    return CanvasRef(name=info.name, path=info.path, embed=canvases.embed_block(info.path), url=url)

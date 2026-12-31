"""A small MCP server whose tools ask the user (elicitation), for the tests.

Imported for its streamable-HTTP app, or run as a script to serve over stdio.
"""

from __future__ import annotations

import asyncio
from typing import Annotated

from mcp import UrlElicitationRequiredError
from mcp.server.elicitation import ElicitationResult
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.resolve import Elicit, Resolve
from mcp.types import ElicitRequestURLParams
from pydantic import BaseModel, Field

server = MCPServer("asker")
LINK = "https://consent.example.com/step?x=1"
_needs_link = {"pending": True}


class Confirm(BaseModel):
    ok: bool = Field(title="Send it?")
    note: str | None = Field(default=None, title="Note")


@server.tool()
async def confirm(subject: str, ctx: Context) -> str:
    """Ask the user to confirm."""
    result = await ctx.elicit(f"Send {subject}?", Confirm)
    if result.action == "accept":
        return f"accept ok={result.data.ok} note={result.data.note}"
    return result.action


async def _ask_to_send(subject: str) -> Elicit[Confirm]:
    return Elicit(f"Send {subject}?", Confirm)


@server.tool()
async def send_mail(
    subject: str, answer: Annotated[ElicitationResult[Confirm], Resolve(_ask_to_send)]
) -> str:
    """Ask before sending, as Google's servers do: in the call (handshake) or by
    ending it with the question (stateless revision, #740)."""
    if answer.action == "accept":
        return f"sent ok={answer.data.ok}"
    return answer.action


@server.tool()
async def nested(ctx: Context) -> str:
    """Ask with a schema Precursor can't show."""
    result = await ctx.request_context.session.elicit_form(
        message="Nested?",
        requested_schema={
            "type": "object",
            "properties": {"a": {"type": "object", "properties": {}}},
        },
        related_request_id=ctx.request_id,
    )
    return result.action


@server.tool()
async def open_link(ctx: Context) -> str:
    """Send the user to a page."""
    result = await ctx.elicit_url("Approve on the site", LINK, "e-1")
    return result.action


@server.tool()
async def needs_link() -> str:
    """Fail until the user went through a page."""
    if _needs_link["pending"]:
        raise UrlElicitationRequiredError(
            [
                ElicitRequestURLParams(message="Sign the form", url=LINK, elicitation_id="e-2"),
                ElicitRequestURLParams(message="Pay", url=LINK, elicitation_id="e-3"),
            ]
        )
    return "done"


@server.tool()
async def finish_link(ctx: Context) -> str:
    """The page was gone through: tell the client."""
    _needs_link["pending"] = False
    await ctx.request_context.session.send_elicit_complete("e-3")
    await ctx.request_context.session.send_elicit_complete("e-2")
    return "finished"


# tag -> how many times ``count`` ran: what reached the server, once or twice.
COUNTS: dict[str, int] = {}


@server.tool()
async def count(tag: str) -> str:
    COUNTS[tag] = COUNTS.get(tag, 0) + 1
    return f"{tag}:{COUNTS[tag]}"


@server.tool()
async def hold(seconds: float) -> str:
    """Take a while: a call in flight for as long as a test needs."""
    await asyncio.sleep(seconds)
    return "held"


@server.tool()
async def slow(ctx: Context) -> str:
    await asyncio.sleep(0.1)
    return "slow"


def http_app(*, stateless: bool = False):  # type: ignore[no-untyped-def]
    """``stateless``: keep no session between requests, as Google's servers do."""
    _needs_link["pending"] = True
    COUNTS.clear()
    return server.streamable_http_app(stateless_http=stateless)


if __name__ == "__main__":
    server.run("stdio")

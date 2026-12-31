"""A tool call to a server that asks the user by ending the call (SEP-2322).

On MCP's stateless revision (2026-07-28, see ``negotiation.py``) a server
can't send a request in the middle of a call. It ends the call with an
``InputRequiredResult`` instead: questions, and an opaque ``request_state``.
The client answers each question and sends the call again with the answers and
the state, until a real result comes back.

The questions go through the session's own callbacks
(``ClientSession.dispatch_input_request``), so an elicitation reaches
``elicitation._on_elicit`` exactly as an in-call one does: the card in the
conversation that made the call, the timeout, the unattended decline, the
note the model sees. This runs inside the call's ``elicitation.serving``
context, so calls side by side each find their own conversation (#735).

Precursor offers neither sampling nor roots: those questions get the SDK's
default error answer, which ends the call with an error result.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp import InputRequiredRoundsExceededError, MCPError, types
from mcp.client.session import ClientRequestContext

from precursor.backend.services.mcp.elicitation import error_result

try:  # the SDK's own retry loop, from a private module: pinned by ``mcp>=2.2,<3``
    from mcp.client._input_required import run_input_required_driver
except ImportError:  # pragma: no cover - a release that moved it
    run_input_required_driver = None  # type: ignore[assignment]

# Whether this SDK can answer input requests; ``negotiation`` keeps the handshake if not.
SUPPORTED = run_input_required_driver is not None

if TYPE_CHECKING:
    from mcp import ClientSession

    from precursor.backend.services.mcp.elicitation import CallScope

# Rounds of questions one call may take before it is given up (the SDK's default).
MAX_ROUNDS = 10


class CallStopped(RuntimeError):
    """The turn that made the call stopped while the server waited for an answer."""


async def call_tool(
    session: ClientSession,
    name: str,
    args: dict[str, Any],
    *,
    meta: Any = None,
    scope: CallScope | None = None,
) -> Any:
    """``session.call_tool``, answering the questions the server ends it with."""
    # ``meta`` only when there is one: a plain call stays as it was.
    extra = {"meta": meta} if meta is not None else {}
    if not SUPPORTED or not isinstance(
        getattr(session, "discover_result", None), types.DiscoverResult
    ):
        # The handshake: a server asks in the middle of the call, never this way.
        return await session.call_tool(name, args, **extra)
    first = await session.call_tool(name, args, allow_input_required=True, **extra)
    if not isinstance(first, types.InputRequiredResult):
        return first
    refused: list[types.ErrorData] = []

    async def dispatch(key: str, request: types.InputRequest) -> Any:
        context = ClientRequestContext(
            session=session,
            request_id=key,
            meta=request.params.meta if request.params else None,
        )
        answer = await session.dispatch_input_request(context, request)
        if isinstance(answer, types.ErrorData):
            refused.append(answer)
        return answer

    async def retry(responses: types.InputResponses | None, state: str | None) -> Any:
        if scope is not None and scope.ended.is_set():
            # Stopped: the answer (a cancel) has nobody to serve. The call is
            # stateless, so not sending it again leaves nothing behind.
            raise CallStopped(f"Tool call '{name}' was stopped")
        return await session.call_tool(
            name,
            args,
            input_responses=responses,
            request_state=state,
            allow_input_required=True,
            **extra,
        )

    try:
        return await run_input_required_driver(
            first, dispatch=dispatch, retry=retry, max_rounds=MAX_ROUNDS
        )
    except InputRequiredRoundsExceededError:
        return error_result(
            f"Tool '{name}' kept asking for more input after {MAX_ROUNDS} rounds of "
            "questions, so Precursor gave up on it."
        )
    except MCPError as exc:
        if not refused:
            raise
        return error_result(
            f"Tool '{name}' asked for something Precursor doesn't offer ({exc.message})."
        )

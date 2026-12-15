"""Reading what went wrong in an MCP connect or call.

The SDK's transports run inside anyio task groups, so a failure arrives wrapped
in exception groups and chains. These helpers find the real cause, describe it
in plain words, and tell a dead session from a wrong call.
"""

from __future__ import annotations

import asyncio


def _find_in_exception(exc: BaseException, exc_type: type[BaseException]) -> BaseException | None:
    """Locate an ``exc_type`` instance within ``exc``.

    The MCP SDK's streamable-http transport runs inside an anyio task group, so
    an exception raised in a callback (e.g. our ``WorkIQAuthRequiredError`` from
    the OAuth redirect handler) surfaces wrapped in a ``BaseExceptionGroup``.
    Walk the group members plus the ``__cause__``/``__context__`` chain so the
    real cause is still recognised instead of degrading to a generic error.
    """
    seen: set[int] = set()

    def _walk(node: BaseException | None) -> BaseException | None:
        if node is None or id(node) in seen:
            return None
        seen.add(id(node))
        if isinstance(node, exc_type):
            return node
        if isinstance(node, BaseExceptionGroup):
            for sub in node.exceptions:
                hit = _walk(sub)
                if hit is not None:
                    return hit
        for chained in (node.__cause__, node.__context__):
            hit = _walk(chained)
            if hit is not None:
                return hit
        return None

    return _walk(exc)


def _describe_exception(exc: BaseException) -> str:
    """Return a concise, human-readable summary of ``exc``.

    The MCP SDK's streamable-http transport runs inside an anyio task group, so
    a failed connect/sign-in surfaces as a ``BaseExceptionGroup`` whose ``str()``
    is the opaque "unhandled errors in a TaskGroup (N sub-exceptions)". Flatten
    the group into its leaf exceptions (following the ``__cause__``/``__context__``
    chain) and join their messages so callers can surface the real reason instead
    of the useless wrapper.
    """
    seen: set[int] = set()
    leaves: list[str] = []

    def _leaf_text(node: BaseException) -> str:
        message = str(node).strip()
        return message or type(node).__name__

    def _walk(node: BaseException | None) -> None:
        if node is None or id(node) in seen:
            return
        seen.add(id(node))
        if isinstance(node, BaseExceptionGroup):
            for sub in node.exceptions:
                _walk(sub)
            return
        # A timeout reaches here as ``ConnectTimeout`` chained onto anyio's
        # deadline cancellation, whose "Cancelled via cancel scope …" text is the
        # mechanism, not the cause. Keep walking past it without reporting it.
        if not isinstance(node, asyncio.CancelledError):
            text = _leaf_text(node)
            if text not in leaves:
                leaves.append(text)
        for chained in (node.__cause__, node.__context__):
            _walk(chained)

    _walk(exc)
    return "; ".join(leaves) if leaves else _leaf_text(exc)


_UNKNOWN_TOOL_MARKERS = (
    "unknown tool",
    "tool not found",
    "no such tool",
    "method not found",
    "is not a registered tool",
)


def _looks_like_unknown_tool(exc: BaseException) -> bool:
    """Whether ``exc`` reads as "that tool does not exist on this server".

    MCP servers report a missing tool inconsistently (a JSON-RPC "Method not
    found", a plain ``ValueError``, an SDK ``MCPError``), and none of it is
    typed, so match on the message. A false positive only costs one extra
    ``list_tools`` plus a retry that fails the same way.
    """
    text = _describe_exception(exc).lower()
    return any(marker in text for marker in _UNKNOWN_TOOL_MARKERS)


_DEAD_SESSION_MARKERS = (
    # The SDK synthesises this JSON-RPC error when the endpoint answers a POST
    # with HTTP 404, i.e. it no longer recognises our ``Mcp-Session-Id``. The
    # wording reads like a local lapse, which is why it has to be matched here
    # rather than left to leak to the model as-is.
    "session terminated",
    # Our own ``_ServerWorker`` reporting that its session task has gone.
    "session is not running",
    "session closed",
    # httpx2/anyio transport teardown against a flapping endpoint.
    "server disconnected",
    "peer closed connection",
    "connection reset",
    "remote protocol error",
    "all connection attempts failed",
)


def _http_status_in(exc: BaseException) -> int | None:
    """The HTTP status behind ``exc``, when an HTTP error response caused it.

    MCP 2 reports a failed POST as an ``MCPError`` stand-in, which
    :mod:`~precursor.backend.services.mcp.transport` re-tags with the status;
    only the GET stream still raises ``httpx2.HTTPStatusError``.
    """
    import httpx2

    from precursor.backend.services.mcp.transport import MCPHTTPStatusError

    tagged = _find_in_exception(exc, MCPHTTPStatusError)
    if isinstance(tagged, MCPHTTPStatusError):
        return tagged.status
    hit = _find_in_exception(exc, httpx2.HTTPStatusError)
    return hit.response.status_code if isinstance(hit, httpx2.HTTPStatusError) else None


def is_transport_failure(exc: BaseException) -> bool:
    """Whether ``exc`` means "the session died", not "the call was wrong".

    Covers a remote 404 (the endpoint forgot our session), any 5xx, and the
    socket-level teardowns that a flapping endpoint produces. None of these say
    anything about the *arguments*, so the caller should recycle the session and
    retry rather than let the model re-plan around a phantom problem.
    """
    status = _http_status_in(exc)
    if status is not None and (status == 404 or status >= 500):
        return True
    text = _describe_exception(exc).lower()
    return any(marker in text for marker in _DEAD_SESSION_MARKERS)


def describe_transport_failure(exc: BaseException) -> str:
    """A plain-English reason for a transport failure, safe to show the model."""
    status = _http_status_in(exc)
    if status is not None:
        return f"the remote MCP endpoint returned HTTP {status}"
    text = _describe_exception(exc)
    if "session terminated" in text.lower():
        return "the remote MCP endpoint no longer recognises our session (HTTP 404)"
    return f"the MCP session dropped ({text})"

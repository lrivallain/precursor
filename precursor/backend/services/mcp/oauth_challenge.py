"""Drive a sign-in the MCP server itself didn't ask for.

Some servers answer ``initialize`` and ``tools/list`` without a token and only
refuse a ``tools/call`` (Google Workspace's do). Opening a session is then not
enough to sign in: the OAuth provider only starts its flow on a 401. So the
sign-in hands the provider one request and answers it, locally, with a 401;
the provider takes it from there exactly as if the server had refused it
(discovery, the browser grant, the code exchange, the stored tokens), its other
requests going out through an ordinary client, proxy settings included.
"""

from __future__ import annotations

import httpx2
from mcp.client.auth import OAuthClientProvider

from precursor.backend.services.mcp.transport import HTTP_TIMEOUT_SECONDS


class SignInNotCompletedError(RuntimeError):
    """The authorization ran to its end without storing a token."""


async def force_authorization(provider: OAuthClientProvider, url: str) -> None:
    """Run ``provider``'s authorization for the MCP endpoint at ``url``.

    The request the provider replays once signed in is a JSON-RPC ``ping``
    outside any session; whatever the server answers it is ignored, since only
    the tokens the flow stored matter.
    """
    ping = {"jsonrpc": "2.0", "id": "sign-in", "method": "ping"}
    async with httpx2.AsyncClient(timeout=HTTP_TIMEOUT_SECONDS) as client:
        request = client.build_request("POST", url, json=ping)
        flow = provider.async_auth_flow(request)
        challenged = False
        try:
            outgoing = await flow.__anext__()
            while True:
                if not challenged and outgoing.url == request.url:
                    challenged = True
                    response = httpx2.Response(401, request=outgoing)
                else:
                    response = await client.send(outgoing)
                outgoing = await flow.asend(response)
        except StopAsyncIteration:
            pass
        finally:
            await flow.aclose()
    if provider.context.current_tokens is None:
        raise SignInNotCompletedError("The sign-in finished without a token.")

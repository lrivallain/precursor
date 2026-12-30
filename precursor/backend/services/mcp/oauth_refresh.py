"""One credential, several providers: never spend a refresh token twice.

A credential is held by several OAuth providers at once (a warm session, the
keep-alive, an agent's bearer, servers sharing a sign-in), each with the tokens
it loaded in memory. The first to refresh stores new tokens; where refresh
tokens rotate, the others still hold the spent one, and presenting it can get
the whole token family revoked. So before a provider decides to refresh, it
takes the tokens a sibling stored meanwhile, and a refused refresh gets the
same second look.

And a token request only ever goes to the token endpoint the authorization
server published: without its metadata the SDK would post the refresh token
(and a confidential client's secret) to ``<MCP server>/token``. Entra profiles
keep the SDK's behaviour (their endpoints are well known and public clients).
"""

from __future__ import annotations

from collections.abc import AsyncGenerator
from typing import TYPE_CHECKING, Any

import httpx2

if TYPE_CHECKING:
    from mcp.client.auth.oauth2 import OAuthContext

    from precursor.backend.services.mcp.oauth_profile import OAuthProfile


class AuthorizationServerUnknownError(RuntimeError):
    """No authorization-server metadata, so no token endpoint to send a request to."""


class StoredTokenAdoption:
    """Mixin for an ``OAuthClientProvider`` subclass with a ``_profile`` and ``_trace``."""

    context: OAuthContext
    _initialized: bool
    _profile: OAuthProfile

    if TYPE_CHECKING:

        def _trace(self, phase: str, *, level: int = ..., **detail: Any) -> None: ...

    async def _adopt_newer_stored_tokens(self) -> bool:
        """Take the tokens stored since this provider loaded its own, if any."""
        from precursor.backend.services.mcp.workiq_preview import (
            _TOKEN_EXPIRY_SKEW_SECONDS,
            _stored_token_expiry,
        )

        held = self.context.current_tokens
        stored = await self.context.storage.get_tokens()
        if stored is None or held is None or stored.access_token == held.access_token:
            return False
        expiry = await _stored_token_expiry(stored, self._profile)
        self.context.current_tokens = stored
        self.context.token_expiry_time = (
            expiry.timestamp() - _TOKEN_EXPIRY_SKEW_SECONDS if expiry else None
        )
        self._trace("adopted the tokens another holder of this credential renewed")
        return True

    async def _auth_flow(
        self, request: httpx2.Request
    ) -> AsyncGenerator[httpx2.Request, httpx2.Response]:
        if self._initialized and not self.context.is_token_valid():
            await self._adopt_newer_stored_tokens()
        flow = super()._auth_flow(request)  # type: ignore[misc]
        try:
            outgoing = await flow.__anext__()
            while True:
                outgoing = await flow.asend((yield outgoing))
        except StopAsyncIteration:
            return
        finally:
            await flow.aclose()

    def _require_token_endpoint(self) -> None:
        if self.context.oauth_metadata is None and not self._profile.entra:
            raise AuthorizationServerUnknownError(
                f"{self._profile.label}: its authorization server could not be reached."
            )

    async def _refresh_token(self) -> httpx2.Request:
        self._require_token_endpoint()
        return await super()._refresh_token()  # type: ignore[misc,no-any-return]

    async def _exchange_token_authorization_code(self, *args: Any) -> httpx2.Request:
        self._require_token_endpoint()
        return await super()._exchange_token_authorization_code(*args)  # type: ignore[misc,no-any-return]

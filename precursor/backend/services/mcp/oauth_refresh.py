"""Token requests a user server's credential can trust.

**One credential, several providers.** A credential is held by several OAuth
providers at once (a warm session, the keep-alive, an agent's bearer), each with
the tokens it loaded in memory. Where refresh tokens rotate, two of them
presenting the same one can get the whole token family revoked. So background
providers of a credential renew one at a time (a lock per credential), and each
first takes the tokens a sibling stored meanwhile; a refused refresh gets the
same second look.

**One authorization server.** A token request only goes to the token endpoint
of the authorization server the credential belongs to:

* never without its metadata (the SDK would post the refresh token, and a
  confidential client's secret, to ``<MCP server>/token``);
* never to a server other than the one entered in the settings, which pins
  discovery too (:meth:`_select_authorization_server`);
* for a refresh, never to a server other than the one that issued the tokens,
  recorded at sign-in: a resource that starts advertising another server
  doesn't get the refresh token sent there.

And an entered client authenticates the way that server's metadata says,
checked right before each request (discovery may only have happened in the 401
branch); a registered one the way its registration says (:mod:`oauth_clients`,
which also guards the registration request itself).

Entra profiles (WorkIQ, Agent 365) keep the SDK's behaviour: their endpoints are
well known, their clients public, and Entra doesn't revoke on a reused token.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import AsyncGenerator
from typing import TYPE_CHECKING, Any

import httpx2
from mcp.client.auth.utils import issuers_match

from precursor.backend.services.loop_lock import LoopLock
from precursor.backend.services.mcp import oauth_clients
from precursor.backend.services.mcp.oauth_profile import with_supported_auth_method

if TYPE_CHECKING:
    from mcp.client.auth.oauth2 import OAuthContext

    from precursor.backend.services.mcp.oauth_profile import OAuthProfile


class AuthorizationServerUnknownError(RuntimeError):
    """No trusted token endpoint to send this credential's token request to."""


_renewal_locks: dict[str, LoopLock] = {}


def _renewal_lock(credential: str) -> LoopLock:
    return _renewal_locks.setdefault(credential, LoopLock())


async def _read_setting(key: str) -> str | None:
    from precursor.backend.db import SessionLocal
    from precursor.backend.models import AppSetting

    async with SessionLocal() as session:
        row = await session.get(AppSetting, key)
    if row is None:
        return None
    value = json.loads(row.value)
    return value if isinstance(value, str) else None


async def _write_setting(key: str, value: str) -> None:
    from precursor.backend.db import SessionLocal
    from precursor.backend.services.setting_rows import store_setting

    async with SessionLocal() as session:
        await store_setting(session, key, value)
        await session.commit()


class StoredTokenAdoption:
    """Mixin for an ``OAuthClientProvider`` subclass with a ``_profile``,
    ``_purpose`` and ``_trace``."""

    context: OAuthContext
    _initialized: bool
    _profile: OAuthProfile
    _purpose: str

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
        if self._profile.registers_client:
            # Tokens of a sign-in since: maybe issued to a client it registered.
            self.context.client_info = await self.context.storage.get_client_info()
        self.context.token_expiry_time = (
            expiry.timestamp() - _TOKEN_EXPIRY_SKEW_SECONDS if expiry else None
        )
        self._trace("adopted the tokens another holder of this credential renewed")
        return True

    async def _initialize(self) -> None:
        await super()._initialize()  # type: ignore[misc]
        if self._profile.registers_client and self._purpose != "background":
            # A sign-in authorizes anew: a registration that no longer fits
            # (redirect port, scopes) is replaced, not presented.
            self.context.client_info = await oauth_clients.load_registration(
                self._profile, for_new_grant=True
            )

    def _may_renew(self) -> bool:
        """Whether this request may refresh: not loaded here yet, or expired."""
        return not (self._initialized and self.context.is_token_valid())

    async def _auth_flow(
        self, request: httpx2.Request
    ) -> AsyncGenerator[httpx2.Request, httpx2.Response]:
        # Background holders renew one at a time. A sign-in never waits: it
        # starts from no tokens, so it has nothing to refresh.
        serialized = not self._profile.entra and self._purpose == "background"
        guard = (
            _renewal_lock(self._profile.tokens_key)
            if serialized and self._may_renew()
            else contextlib.nullcontext()
        )
        async with guard:
            if self._initialized and not self.context.is_token_valid():
                await self._adopt_newer_stored_tokens()
            flow = super()._auth_flow(request)  # type: ignore[misc]
            try:
                outgoing = await flow.__anext__()
                while True:
                    outgoing = oauth_clients.check_registration_request(
                        self._profile, self.context, outgoing, request, purpose=self._purpose
                    )
                    outgoing = await flow.asend((yield outgoing))
            except StopAsyncIteration:
                return
            finally:
                await flow.aclose()

    def _select_authorization_server(self, advertised: list[str]) -> str:
        pinned = self._profile.authorization_server
        if pinned and not self._profile.entra:
            return pinned
        return super()._select_authorization_server(advertised)  # type: ignore[misc,no-any-return]

    async def _prepare_token_request(self, *, refresh: bool) -> None:
        """Refuse a token request to an untrusted endpoint; pick the auth method."""
        if self._profile.entra:
            return
        metadata = self.context.oauth_metadata
        if metadata is None:
            raise AuthorizationServerUnknownError(
                f"{self._profile.label}: its authorization server could not be reached."
            )
        issuer = str(metadata.issuer)
        trusted = [self._profile.authorization_server]
        if refresh and self._profile.issuer_key:
            trusted.append(await _read_setting(self._profile.issuer_key))
        for expected in filter(None, trusted):
            if not issuers_match(issuer, expected):
                raise AuthorizationServerUnknownError(
                    f"{self._profile.label}: {issuer} is not the authorization server "
                    f"this sign-in belongs to ({expected})."
                )
        self._apply_supported_auth_method()

    def _apply_supported_auth_method(self) -> None:
        """Authenticate an entered client the way the server's metadata says.

        A registered client keeps the method its registration assigned.
        """
        if not self._profile.registers_client:
            self.context.client_info = with_supported_auth_method(
                self.context.client_info, self.context.oauth_metadata
            )

    async def _drop_rejected_registration(self, response: httpx2.Response) -> None:
        """Forget a registration the authorization server no longer knows."""
        client = self.context.client_info
        if self._profile.registers_client and await oauth_clients.is_invalid_client(response):
            if client is not None:
                await oauth_clients.drop_registration(
                    self._profile, client.client_id, reason="invalid_client"
                )
            self.context.client_info = None

    async def _handle_refresh_response(self, response: httpx2.Response) -> bool:
        if response.status_code != 200:
            await self._drop_rejected_registration(response)
        return await super()._handle_refresh_response(response)  # type: ignore[misc,no-any-return]

    async def _refresh_token(self) -> httpx2.Request:
        await self._prepare_token_request(refresh=True)
        return await super()._refresh_token()  # type: ignore[misc,no-any-return]

    async def _exchange_token_authorization_code(self, *args: Any) -> httpx2.Request:
        await self._prepare_token_request(refresh=False)
        return await super()._exchange_token_authorization_code(*args)  # type: ignore[misc,no-any-return]

    async def _handle_token_response(self, response: Any) -> None:
        if response.status_code not in (200, 201):
            await self._drop_rejected_registration(response)
        await super()._handle_token_response(response)  # type: ignore[misc]
        metadata = self.context.oauth_metadata
        if self._profile.issuer_key and metadata is not None and self.context.current_tokens:
            # The server these tokens came from: a refresh goes there and nowhere else.
            await _write_setting(self._profile.issuer_key, str(metadata.issuer))

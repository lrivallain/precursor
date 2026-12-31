"""The OAuth client a sign-in presents to the authorization server.

A built-in server, or a user server with a client ID entered, presents that
client: it is fixed and nothing about it is stored. A user server with no client
ID has its authorization server register a client for Precursor (RFC 7591) at
its first sign-in. The registration is kept in its own ``AppSetting`` row next to
the tokens (no API returns it, its secret included), and every later sign-in and
renewal presents it again.

Tokens belong to the client they were issued to. Storing a registration for
another client drops the previous client's tokens, and a registration the
authorization server no longer knows (``invalid_client``) is dropped with its
tokens, so the next sign-in registers again.

A registration request only goes to the registration endpoint the authorization
server published, and only from a sign-in: a background connection that finds
no client asks for a sign-in instead, so two flows never register at once.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import httpx2
from mcp.client.auth.utils import issuers_match
from mcp.shared.auth import OAuthClientInformationFull
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.db import SessionLocal
from precursor.backend.models import AppSetting
from precursor.backend.services.mcp import auth_trace
from precursor.backend.services.retention_sweep import rowcount
from precursor.backend.services.setting_rows import store_setting

if TYPE_CHECKING:
    from mcp.client.auth.oauth2 import OAuthContext

    from precursor.backend.services.mcp.oauth_profile import OAuthProfile


class RegistrationUnavailableError(RuntimeError):
    """The authorization server offers no registration endpoint to register with."""


def static_client(profile: OAuthProfile) -> OAuthClientInformationFull | None:
    """The client entered for ``profile``, or ``None`` when it registers one."""
    if profile.registers_client:
        return None
    return OAuthClientInformationFull(
        client_id=profile.client_id,
        client_secret=profile.client_secret,
        redirect_uris=[profile.redirect_uri],
        token_endpoint_auth_method=profile.token_auth_method,
        grant_types=["authorization_code", "refresh_token"],
        response_types=["code"],
        client_name=profile.client_name,
    )


@dataclass(frozen=True, slots=True)
class _Registration:
    """A stored registration, with what Precursor asked for when it registered."""

    client: OAuthClientInformationFull
    redirect_uri: str
    scopes: str | None


def _parse(raw: str | None) -> _Registration | None:
    try:
        stored = json.loads(raw or "null")
        return _Registration(
            client=OAuthClientInformationFull.model_validate(stored["client"]),
            redirect_uri=str(stored["redirect_uri"]),
            scopes=stored.get("scopes"),
        )
    except (ValueError, TypeError, KeyError):
        return None


def _token_keys(profile: OAuthProfile) -> list[str]:
    keys = [profile.tokens_key, profile.issued_at_key]
    return [*keys, profile.issuer_key] if profile.issuer_key else keys


def _fits(profile: OAuthProfile, stored: _Registration) -> bool:
    """Whether a stored registration still covers how ``profile`` signs in.

    A client registered for another redirect URI (the port setting changed) is
    refused at the authorization page, never with ``invalid_client``, and one
    registered for fewer scopes than now configured may be refused them: either
    way the next sign-in registers again. Judged from what was asked for, not
    from what the server echoed, which RFC 7591 lets it narrow or rewrite.
    """
    if stored.redirect_uri != profile.redirect_uri:
        return False
    if not profile.scopes:
        # What's advertised now, where the registration may hold a narrower set.
        return stored.scopes is None
    return set(profile.scopes.split()) <= set((stored.scopes or "").split())


async def _stored(profile: OAuthProfile) -> _Registration | None:
    assert profile.client_key
    async with SessionLocal() as session:
        row = await session.get(AppSetting, profile.client_key)
    return _parse(row.value) if row is not None else None


async def load_registration(
    profile: OAuthProfile, *, for_new_grant: bool = False
) -> OAuthClientInformationFull | None:
    """The client the authorization server registered for ``profile``.

    The tokens it holds keep renewing with it whatever changed since; a new
    authorization (``for_new_grant``) only takes it while it still fits.
    """
    if not profile.client_key:
        return None
    stored = await _stored(profile)
    if stored is None or (for_new_grant and not _fits(profile, stored)):
        return None
    return stored.client


async def still_registered(
    session: AsyncSession, profile: OAuthProfile, client_id: str | None
) -> bool:
    """Whether ``client_id`` is still ``profile``'s registration, in ``session``.

    Called once the caller's token writes are flushed, so the stored client
    can't change before it commits: SQLite has one writer at a time, and the row
    lock covers other databases.
    """
    if not profile.client_key:
        return True
    query = select(AppSetting.value).where(AppSetting.key == profile.client_key)
    stored = _parse(await session.scalar(query.with_for_update()))
    return stored is not None and stored.client.client_id == client_id


async def store_registration(profile: OAuthProfile, client: OAuthClientInformationFull) -> None:
    """Keep the client just registered for ``profile`` (a static client: nothing)."""
    if not profile.client_key:
        return
    async with SessionLocal() as session:
        row = await session.get(AppSetting, profile.client_key)
        previous = _parse(row.value) if row is not None else None
        if previous is None or previous.client.client_id != client.client_id:
            # Tokens stored now were issued to no client or to another one.
            await session.execute(
                delete(AppSetting).where(AppSetting.key.in_(_token_keys(profile)))
            )
        # The scopes asked for: check_registration_request registers the configured ones.
        value = {
            "client": client.model_dump(mode="json"),
            "redirect_uri": profile.redirect_uri,
            "scopes": profile.scopes,
        }
        await store_setting(session, profile.client_key, value)
        await session.commit()
    auth_trace.record(
        profile.server,
        "client registered with the authorization server",
        replaced_registration=previous is not None,
        token_auth_method=client.token_endpoint_auth_method,
        has_client_secret=bool(client.client_secret),
    )


async def drop_registration(profile: OAuthProfile, client_id: str, *, reason: str) -> None:
    """Forget ``profile``'s registration of ``client_id`` and the tokens issued to it.

    Only if it is still the stored one: a holder that presented an older client
    never deletes the registration a sign-in made since.
    """
    if not profile.client_key:
        return
    async with SessionLocal() as session:
        row = await session.get(AppSetting, profile.client_key)
        raw = row.value if row is not None else None
        stored = _parse(raw)
        if stored is None or stored.client.client_id != client_id:
            return
        # Delete that exact value: a registration stored since is never touched.
        gone = await session.execute(
            delete(AppSetting).where(AppSetting.key == profile.client_key, AppSetting.value == raw)
        )
        if rowcount(gone) != 1:
            await session.rollback()
            return
        await session.execute(delete(AppSetting).where(AppSetting.key.in_(_token_keys(profile))))
        await session.commit()
    auth_trace.record(profile.server, "client registration dropped", reason=reason)


async def is_invalid_client(response: httpx2.Response) -> bool:
    """Whether a token endpoint refused the client itself (RFC 6749 §5.2)."""
    if response.status_code not in (400, 401):
        return False
    try:
        body: Any = json.loads(await response.aread())
    except ValueError:
        return False
    return isinstance(body, dict) and body.get("error") == "invalid_client"


def check_registration_request(
    profile: OAuthProfile,
    context: OAuthContext,
    outgoing: httpx2.Request,
    original: httpx2.Request,
    *,
    purpose: str,
) -> httpx2.Request:
    """The request to send for ``outgoing``: a registration only from a sign-in,
    only to the endpoint the authorization server published, with the scopes
    configured for the server.

    The SDK registers when it holds no client, with a POST before the
    authorization (its token requests come only once a client is held). Without
    a published registration endpoint it would post to ``<resource>/register``,
    a server that may not be the authorization server at all.
    """
    if profile.entra or not profile.registers_client or context.client_info is not None:
        return outgoing
    if outgoing is original or outgoing.method != "POST":
        return outgoing
    if purpose == "background":
        from precursor.backend.services.mcp.workiq_preview import WorkIQAuthRequiredError

        raise WorkIQAuthRequiredError(f"{profile.label} needs you to sign in.")
    metadata = context.oauth_metadata
    endpoint = metadata.registration_endpoint if metadata is not None else None
    if endpoint is None or outgoing.url != httpx2.URL(str(endpoint)):
        raise RegistrationUnavailableError(
            f"{profile.label}: its authorization server doesn't register clients "
            "(no registration endpoint). Enter a client ID registered with the provider."
        )
    pinned = profile.authorization_server
    if pinned and metadata is not None and not issuers_match(str(metadata.issuer), pinned):
        raise RegistrationUnavailableError(
            f"{profile.label}: {metadata.issuer} is not the authorization server "
            f"entered for it ({pinned})."
        )
    if not profile.scopes:
        return outgoing
    # The SDK registers the discovered scope; ask for the configured one instead.
    body = {**json.loads(outgoing.content), "scope": profile.scopes}
    return httpx2.Request("POST", outgoing.url, json=body, extensions=outgoing.extensions)

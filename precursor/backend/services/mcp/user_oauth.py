"""Browser OAuth sign-in for user-added MCP servers (``auth = "oauth"``).

A stored server becomes an :class:`OAuthProfile` like the built-in WorkIQ and
Agent 365 ones, so the same flow signs it in, renews it and prompts when it
lapses. The profiles are kept here, in memory, as the manager registers the
servers (:func:`register`), so the sync questions of
:mod:`~precursor.backend.services.mcp.oauth_registry` need no DB.

What differs from the built-ins: the client is the user's (its ID, and a secret
for a confidential client) or, with no client ID entered, one the authorization
server registers for Precursor (:mod:`oauth_clients`), the provider is not Entra (no ``offline_access``,
the authorization URL as the user configured it), the redirect port is one fixed
port the user registered (no fallback), and only the manual sign-in prompt runs
(no hands-free pass).
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import TYPE_CHECKING

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.config import get_settings
from precursor.backend.models import AppSetting
from precursor.backend.services.mcp.oauth_profile import DEFAULT_REDIRECT_PATH, OAuthProfile

if TYPE_CHECKING:
    from precursor.backend.models import MCPServer

# Prefix of the ``AppSetting`` rows holding user servers' credentials; nothing
# else is stored under it, so a cleanup can never reach a built-in's tokens.
KEY_PREFIX = "mcp_oauth:"

_profiles: dict[str, OAuthProfile] = {}


def redirect_uri() -> str:
    """The redirect URI to register with the provider for every user server."""
    return f"http://localhost:{get_settings().mcp_oauth_redirect_port}{DEFAULT_REDIRECT_PATH}"


def credential_keys(row: MCPServer) -> tuple[str, str, str, str, str]:
    """The tokens, issued-at, login-hint, issuer and registered-client rows of a
    user server's sign-in.

    Named after what the tokens belong to, not only the server's id: SQLite hands
    a deleted server's id to the next one, and a sign-in still running when a
    server is deleted or pointed at another client writes its tokens afterwards.
    Those land under a key nothing reads any more, never on the new server.
    Entering a client ID (or clearing it) changes the key too, so the
    registration and its tokens are forgotten with the edit.
    """
    created = row.created_at.replace(tzinfo=None).isoformat() if row.created_at else ""
    identity = "\n".join(
        (created, row.oauth_client_id or "", row.url or "", row.oauth_authorization_server or "")
    )
    base = f"{KEY_PREFIX}{row.id}:{hashlib.sha256(identity.encode()).hexdigest()[:12]}"
    return (
        f"{base}:tokens",
        f"{base}:issued_at",
        f"{base}:login_hint",
        f"{base}:issuer",
        f"{base}:client",
    )


def normalize_scopes(raw: str | None) -> str | None:
    """Scopes as one space-separated string, or ``None`` for "what's advertised"."""
    scopes = [s for s in re.split(r"[\s,]+", raw or "") if s]
    return " ".join(dict.fromkeys(scopes)) or None


def decode_auth_params(raw: str | None) -> dict[str, str]:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    if not isinstance(value, dict):
        return {}
    return {str(k): str(v) for k, v in value.items()}


def profile_from_row(row: MCPServer) -> OAuthProfile | None:
    """The sign-in profile of a stored server, or ``None`` when it has none."""
    if row.auth != "oauth" or row.transport != "streamable_http" or not row.url:
        return None
    tokens_key, issued_at_key, login_hint_key, issuer_key, client_key = credential_keys(row)
    return OAuthProfile(
        server=row.name,
        label=row.name,
        url=row.url,
        client_id=row.oauth_client_id or "",
        redirect_port=get_settings().mcp_oauth_redirect_port,
        client_name="Precursor",
        tokens_key=tokens_key,
        issued_at_key=issued_at_key,
        login_hint_key=login_hint_key,
        issuer_key=issuer_key,
        # Without a client ID the registration is the client, its secret included.
        client_key=None if row.oauth_client_id else client_key,
        client_secret=(row.oauth_client_secret or None) if row.oauth_client_id else None,
        scopes=normalize_scopes(row.oauth_scopes),
        auth_params=tuple(sorted(decode_auth_params(row.oauth_auth_params_json).items())),
        authorization_server=row.oauth_authorization_server or None,
        entra=False,
        port_fallback=False,
        hands_free=False,
    )


def register(name: str, profile: OAuthProfile | None) -> None:
    """Record (or, with ``None``, forget) the sign-in profile of server ``name``."""
    if profile is None:
        _profiles.pop(name, None)
    else:
        _profiles[name] = profile


def profile_of(name: str) -> OAuthProfile | None:
    return _profiles.get(name)


def profiles() -> list[OAuthProfile]:
    return list(_profiles.values())


def credential_changed(before: OAuthProfile | None, after: OAuthProfile | None) -> bool:
    """Whether an edit makes the stored tokens belong to another client or resource."""
    if before is None:
        return False
    return after is None or after.tokens_key != before.tokens_key


async def forget_credential(session: AsyncSession, profile: OAuthProfile) -> None:
    """Delete the sign-in stored for ``profile``, and nothing else.

    Runs in the caller's transaction, so it goes (or stays) with the server row.
    """
    keys = [profile.tokens_key, profile.issued_at_key, profile.login_hint_key]
    keys += [key for key in (profile.issuer_key, profile.client_key) if key]
    await session.execute(delete(AppSetting).where(AppSetting.key.in_(keys)))

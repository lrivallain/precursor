"""DB-backed CRUD + manager hydration for user-defined MCP servers."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable
from typing import Any

import httpx2
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.db import SessionLocal
from precursor.backend.models import MCPServer
from precursor.backend.services.mcp import oauth_groups, user_oauth
from precursor.backend.services.mcp.client import (
    MCPClientManager,
    get_mcp_client_manager,
)
from precursor.backend.services.mcp.entra_auth import build_auth
from precursor.backend.services.mcp.oauth_profile import OAuthProfile

logger = logging.getLogger(__name__)


def _decode_args(raw: str | None) -> list[str]:
    if not raw:
        return []
    try:
        v = json.loads(raw)
    except (TypeError, ValueError):
        return []
    return [str(x) for x in v] if isinstance(v, list) else []


def _decode_headers(raw: str | None) -> dict[str, str]:
    if not raw:
        return {}
    try:
        v = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    if not isinstance(v, dict):
        return {}
    return {str(k): str(x) for k, x in v.items()}


def apply_to_manager(row: MCPServer, manager: MCPClientManager | None = None) -> None:
    """Register (or replace) a user MCP server in the in-memory manager.

    An OAuth server signs in with the profile :func:`sync_oauth` registered for
    it, which knows the sign-in it shares with other servers.
    """
    manager = manager or get_mcp_client_manager()
    profile = user_oauth.profile_of(row.name) if row.auth == "oauth" else None
    auth_provider: httpx2.Auth | None
    if profile is not None:
        from precursor.backend.services.mcp.workiq_preview import build_oauth_provider

        auth_provider = build_oauth_provider(profile=profile)
    else:
        auth_provider = build_auth(row.auth, row.auth_tenant, row.auth_resource)
    manager.register_user_entry(
        name=row.name,
        transport=row.transport,  # type: ignore[arg-type]
        url=row.url,
        command=row.command,
        args=_decode_args(row.args_json),
        headers=_decode_headers(row.headers_json) or None,
        auth_provider=auth_provider,
    )


async def retire_session(name: str, manager: MCPClientManager | None = None) -> None:
    """Close a user server's warm session and forget its sign-in verdict after an edit,
    so the next call connects with what is stored now, not what the old session held."""
    manager = manager or get_mcp_client_manager()
    if (profile := user_oauth.profile_of(name)) is not None:
        # A sign-in waiting on the browser would store tokens for what was edited away.
        from precursor.backend.services.mcp.workiq_preview import cancel_reauthenticate_workiq

        cancel_reauthenticate_workiq(profile)
    manager.clear_auth_required(name)
    await manager.retire_worker(name)


def remove_from_manager(name: str, manager: MCPClientManager | None = None) -> None:
    """Drop a user MCP server (deleted or renamed) from the manager and the registry."""
    (manager or get_mcp_client_manager()).unregister_user_entry(name)
    user_oauth.register(name, None)


async def sync_oauth(session: AsyncSession) -> oauth_groups.Plan:
    """Reconcile the stored sign-ins with the servers as ``session`` has them.

    Call it before committing a change to the servers, then
    :func:`install_oauth` once committed.
    """
    await session.flush()  # the change itself: sessions here don't autoflush
    return await oauth_groups.reconcile(session, user_oauth.registered())


async def install_oauth(
    plan: oauth_groups.Plan, manager: MCPClientManager | None = None, *, skip: str | None = None
) -> None:
    """Register the profiles now stored and refresh the servers ``plan`` changed
    (``skip``: the server the caller re-applies itself).

    A server on another sign-in loses its session; one whose scopes only grew
    keeps it, and is asked to sign in again when its tokens lack them.
    """
    manager = manager or get_mcp_client_manager()
    profiles = await oauth_groups.install()
    changed = [name for name in plan.changed if name != skip and manager.get(name) is not None]
    if changed:
        async with SessionLocal() as session:
            query = select(MCPServer).where(MCPServer.name.in_(changed))
            rows = (await session.execute(query)).scalars().all()
        for row in rows:
            apply_to_manager(row, manager)
            if row.name in plan.rekeyed:
                manager.clear_auth_required(row.name)
                await manager.retire_worker(row.name)
    await flag_missing_scopes(profiles, plan.grown, manager)


async def flag_missing_scopes(
    profiles: dict[str, OAuthProfile], names: Iterable[str], manager: MCPClientManager
) -> None:
    """Ask the sign-ins of ``names`` again where their stored token lacks scopes
    their group asks for (the whole group: one sign-in covers it)."""
    families = {profiles[name].tokens_key: profiles[name] for name in names if name in profiles}
    for family, profile in families.items():
        granted = await oauth_groups.granted_scopes(profile)
        if granted is None or not set((profile.scopes or "").split()) - granted:
            continue
        for name, member in profiles.items():
            if member.tokens_key == family and manager.get(name) is not None:
                manager.mark_auth_required(name)


async def hydrate_user_entries() -> None:
    """Load every user-defined MCP server into the manager. Idempotent."""
    manager = get_mcp_client_manager()
    async with oauth_groups.changes:
        try:
            async with SessionLocal() as session:
                await sync_oauth(session)  # adopts the sign-ins of earlier builds
                await session.commit()
        except Exception:  # never keep the servers from loading over it
            logger.warning("Could not reconcile the stored MCP sign-ins.", exc_info=True)
        profiles = await oauth_groups.install()
    async with SessionLocal() as session:
        rows = (await session.execute(select(MCPServer))).scalars().all()
    for row in rows:
        try:
            apply_to_manager(row, manager)
        except ValueError as exc:
            logger.warning("Skipping user MCP server '%s': %s", row.name, exc)
    # Scopes added before a restart, or tokens adopted from an earlier build,
    # may not cover a group's scopes: ask for that sign-in again now.
    await flag_missing_scopes(profiles, profiles, manager)


def to_public_dict(row: MCPServer) -> dict[str, Any]:
    """JSON-safe view of a stored entry; redacts header values and the client secret."""
    header_keys = sorted(_decode_headers(row.headers_json).keys())
    return {
        "id": row.id,
        "name": row.name,
        "transport": row.transport,
        "url": row.url,
        "command": row.command,
        "args": _decode_args(row.args_json),
        "header_keys": header_keys,
        "auth": row.auth,
        "auth_tenant": row.auth_tenant,
        "auth_resource": row.auth_resource,
        **_oauth_meta(row),
    }


def _oauth_meta(row: MCPServer | None) -> dict[str, Any]:
    """The OAuth sign-in settings of a stored entry, never the secret itself."""
    if row is None or row.auth != "oauth":
        return {
            "oauth_client_id": None,
            "oauth_client_secret_set": False,
            "oauth_scopes": None,
            "oauth_auth_params": {},
            "oauth_authorization_server": None,
            "oauth_credential": "auto",
        }
    return {
        "oauth_client_id": row.oauth_client_id,
        "oauth_client_secret_set": bool(row.oauth_client_secret),
        "oauth_scopes": user_oauth.normalize_scopes(row.oauth_scopes),
        "oauth_auth_params": user_oauth.decode_auth_params(row.oauth_auth_params_json),
        "oauth_authorization_server": row.oauth_authorization_server,
        "oauth_credential": oauth_groups.decode_credential(row.oauth_credential),
    }


def enrich_with_user_meta(base: dict[str, Any], row: MCPServer | None) -> dict[str, Any]:
    """Attach DB-only fields (id, header_keys, auth) to a status dict when user-defined,
    and the sign-in it shares with other servers (``auth_family``) when it has one."""
    from precursor.backend.services.mcp.oauth_registry import credential_key

    family = credential_key(base["name"]) if base.get("oauth") else None
    base = {**base, "auth_family": family}
    if row is None:
        return {
            **base,
            "id": None,
            "header_keys": [],
            "auth": "none",
            "auth_tenant": None,
            "auth_resource": None,
            **_oauth_meta(None),
        }
    meta = to_public_dict(row)
    return {**base, **{k: meta[k] for k in _USER_META_KEYS}}


_USER_META_KEYS = (
    "id",
    "header_keys",
    "auth",
    "auth_tenant",
    "auth_resource",
    "oauth_client_id",
    "oauth_client_secret_set",
    "oauth_scopes",
    "oauth_auth_params",
    "oauth_authorization_server",
    "oauth_credential",
)


async def get_row_by_name(session: AsyncSession, name: str) -> MCPServer | None:
    result = await session.execute(select(MCPServer).where(MCPServer.name == name))
    return result.scalar_one_or_none()

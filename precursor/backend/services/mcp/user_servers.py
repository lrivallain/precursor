"""DB-backed CRUD + manager hydration for user-defined MCP servers."""

from __future__ import annotations

import json
import logging
from typing import Any

import httpx2
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.db import SessionLocal
from precursor.backend.models import MCPServer
from precursor.backend.services.mcp import user_oauth
from precursor.backend.services.mcp.client import (
    MCPClientManager,
    get_mcp_client_manager,
)
from precursor.backend.services.mcp.entra_auth import build_auth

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
    """Register (or replace) a user MCP server in the in-memory manager."""
    manager = manager or get_mcp_client_manager()
    profile = user_oauth.profile_from_row(row)
    user_oauth.register(row.name, profile)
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


async def hydrate_user_entries() -> None:
    """Load every user-defined MCP server into the manager. Idempotent."""
    manager = get_mcp_client_manager()
    async with SessionLocal() as session:
        rows = (await session.execute(select(MCPServer))).scalars().all()
    for row in rows:
        try:
            apply_to_manager(row, manager)
        except ValueError as exc:
            logger.warning("Skipping user MCP server '%s': %s", row.name, exc)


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
        }
    return {
        "oauth_client_id": row.oauth_client_id,
        "oauth_client_secret_set": bool(row.oauth_client_secret),
        "oauth_scopes": user_oauth.normalize_scopes(row.oauth_scopes),
        "oauth_auth_params": user_oauth.decode_auth_params(row.oauth_auth_params_json),
        "oauth_authorization_server": row.oauth_authorization_server,
    }


def enrich_with_user_meta(base: dict[str, Any], row: MCPServer | None) -> dict[str, Any]:
    """Attach DB-only fields (id, header_keys, auth) to a status dict when user-defined."""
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
)


async def get_row_by_name(session: AsyncSession, name: str) -> MCPServer | None:
    result = await session.execute(select(MCPServer).where(MCPServer.name == name))
    return result.scalar_one_or_none()

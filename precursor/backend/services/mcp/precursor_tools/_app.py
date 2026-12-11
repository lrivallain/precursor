"""Loopback calls from a stdio MCP child to the Precursor app's REST API.

A stdio child is not the process that owns turns, agent runs or automated plan
runs (they live in the app's event loop), so tools that start or watch them call
the app over loopback.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING, Any

from precursor.backend.services.links import app_base_url

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

AppResult = tuple[Any, dict[str, Any] | None]
Local = Callable[["AsyncSession"], Awaitable[Any]]


async def app_call(
    method: str, path: str, payload: dict[str, Any] | None = None, *, timeout: float = 30.0
) -> AppResult:
    """Call the app; ``(json body, None)`` on success, ``(None, error dict)`` on failure."""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.request(method, f"{app_base_url()}{path}", json=payload)
    except httpx.HTTPError as exc:
        return None, {"error": f"The Precursor app is not reachable: {exc}"}
    if resp.status_code >= 400:
        try:
            detail = resp.json().get("detail", resp.text)
        except ValueError:
            detail = resp.text
        return None, {"error": str(detail)}
    if not resp.content:
        return None, None
    try:
        return resp.json(), None
    except ValueError:
        return resp.text, None


async def app_post(path: str, payload: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """POST to the app; the error dict on failure, else ``None``."""
    _, error = await app_call("POST", path, payload)
    return error


async def route_call(
    method: str,
    path: str,
    local: Local,
    payload: dict[str, Any] | None = None,
    *,
    timeout: float = 30.0,
) -> Any:
    """The route's answer: in-process when this is the app (``local``, the route's
    handler), else over loopback; an ``{"error": ...}`` dict when it refuses."""
    from fastapi import HTTPException
    from fastapi.encoders import jsonable_encoder

    from precursor.backend.db import SessionLocal
    from precursor.backend.services.events import is_app_process

    if is_app_process():
        try:
            async with SessionLocal() as session:
                return jsonable_encoder(await local(session))
        except HTTPException as exc:
            return {"error": str(exc.detail)}
    data, error = await app_call(method, path, payload, timeout=timeout)
    return error if error is not None else data

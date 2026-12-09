"""Loopback calls from a stdio MCP child to the Precursor app's REST API.

A stdio child is not the process that owns turns, agent runs or automated plan
runs (they live in the app's event loop), so tools that start or watch them call
the app over loopback.
"""

from __future__ import annotations

from typing import Any

from precursor.backend.services.links import app_base_url

AppResult = tuple[Any, dict[str, Any] | None]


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

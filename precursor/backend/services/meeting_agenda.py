"""Fetch the user's upcoming M365 agenda via the WorkIQ MCP server.

The Live "Context" section lets the user link a calendar meeting so its invitees
seed the summary's attendees. There's no direct Graph integration in Precursor;
instead we call the built-in ``workiq`` MCP server (Microsoft 365) programmatically
through the MCP client manager. Best-effort and fail-closed: if WorkIQ isn't
configured/authenticated, we report ``available=False`` with a detail message so
the UI degrades gracefully.
"""

from __future__ import annotations

import json
import logging
from datetime import timedelta
from typing import Any
from urllib.parse import quote

from precursor.backend.clock import utcnow
from precursor.backend.services.mcp.client import get_mcp_client_manager

logger = logging.getLogger(__name__)

WORKIQ_SERVER = "workiq"
# Linked-meeting bodies are stored for context; cap them so a huge invite can't
# bloat the session row.
_BODY_MAX_CHARS = 60000


def _sanitize_iso(value: str | None) -> str | None:
    """Accept a browser ISO timestamp (e.g. 2026-07-13T00:00:00.000Z) for Graph.

    Trims to whole seconds and ensures a trailing ``Z``; rejects anything that
    doesn't look like an ISO datetime so a bad query param can't break the call.
    """
    if not value or "T" not in value:
        return None
    v = value.strip()
    if "." in v:
        head, _, tail = v.partition(".")
        v = head + ("Z" if tail.endswith("Z") or v.endswith("Z") else "")
    if not v.endswith("Z") and "+" not in v[11:]:
        v = f"{v}Z"
    # Basic shape guard: YYYY-MM-DDTHH:MM:SSZ
    if len(v) < 17:
        return None
    return v


def _result_to_json(payload: Any) -> Any:
    """Coerce an MCP tool result (text blocks or structured_content) to JSON."""
    structured = getattr(payload, "structured_content", None)
    if isinstance(structured, (dict, list)):
        return structured
    content = getattr(payload, "content", None)
    if content:
        texts: list[str] = []
        for block in content:
            text = getattr(block, "text", None)
            if isinstance(text, str):
                texts.append(text)
        joined = "\n".join(texts).strip()
        if joined:
            try:
                return json.loads(joined)
            except json.JSONDecodeError:
                return None
    return None


def _events_from(data: Any) -> list[dict[str, Any]]:
    """Extract a list of raw Graph event dicts from a variety of shapes.

    WorkIQ's ``fetch`` wraps results as ``{"results": [{"data": {...}, ...}]}``
    where each ``data`` is the Graph payload (with a ``value`` collection). We
    also tolerate a bare Graph payload or a plain list.
    """
    if isinstance(data, dict) and isinstance(data.get("results"), list):
        out: list[dict[str, Any]] = []
        for res in data["results"]:
            if isinstance(res, dict) and res.get("statusCode") in (None, 200):
                out.extend(_events_from(res.get("data")))
        return out
    if isinstance(data, dict):
        for key in ("value", "events", "items"):
            v = data.get(key)
            if isinstance(v, list):
                return [e for e in v if isinstance(e, dict)]
        if "subject" in data:
            return [data]
        return []
    if isinstance(data, list):
        return [e for e in data if isinstance(e, dict)]
    return []


def _person_name(entry: Any) -> tuple[str, str | None]:
    """Return (name, email) from a Graph recipient/attendee shape."""
    if not isinstance(entry, dict):
        return (str(entry), None)
    email = entry.get("emailAddress") if isinstance(entry.get("emailAddress"), dict) else None
    if email:
        return (str(email.get("name") or email.get("address") or "").strip(), email.get("address"))
    name = entry.get("name") or entry.get("displayName") or ""
    return (str(name).strip(), entry.get("address") or entry.get("email"))


def _iso(value: Any) -> str | None:
    """Turn a Graph dateTimeTimeZone ({dateTime, timeZone}) into an ISO string.

    Graph returns naive dateTimes with a separate timeZone; append 'Z' when it's
    UTC (and trim the 7-digit fraction) so the browser doesn't read it as local.
    """
    if isinstance(value, dict):
        dt = value.get("dateTime")
        tz = str(value.get("timeZone") or "")
        if isinstance(dt, str):
            if "." in dt:
                head, frac = dt.split(".", 1)
                dt = f"{head}.{frac[:3]}"
            if tz.upper() in ("UTC", "") and not dt.endswith("Z") and "+" not in dt:
                dt = f"{dt}Z"
            return dt
        return None
    return value if isinstance(value, str) else None


def _join_url(raw: dict[str, Any]) -> str | None:
    """The Teams join URL (``onlineMeeting.joinUrl``), used later to locate the
    meeting's transcript via Graph. Null for non-Teams / non-online events."""
    om = raw.get("onlineMeeting")
    if isinstance(om, dict):
        url = om.get("joinUrl") or om.get("joinWebUrl")
        if isinstance(url, str) and url.strip():
            return url.strip()
    return None


def _normalize_event(raw: dict[str, Any]) -> dict[str, Any]:
    organizer_name, _ = _person_name(raw.get("organizer"))
    attendees: list[dict[str, Any]] = []
    for a in raw.get("attendees") or []:
        name, email = _person_name(a)
        if name:
            attendees.append({"name": name, "email": email})
    preview = raw.get("bodyPreview")
    return {
        "id": raw.get("id"),
        "subject": str(raw.get("subject") or "(no subject)"),
        "start": _iso(raw.get("start")),
        "end": _iso(raw.get("end")),
        "organizer": organizer_name or None,
        "attendees": attendees,
        "is_online": bool(raw.get("isOnlineMeeting")),
        "join_url": _join_url(raw),
        "body_preview": (str(preview)[:4000] if isinstance(preview, str) else None),
    }


def _calendar_path(start: str, end: str, order: str) -> str:
    return (
        "/me/calendarView"
        f"?startDateTime={start}"
        f"&endDateTime={end}"
        # No full ``body``: a week of HTML invites overflows a single MCP
        # response. It's fetched per meeting on link (``fetch_event_body``).
        "&$select=subject,start,end,organizer,attendees,isOnlineMeeting,"
        "onlineMeeting,bodyPreview"
        f"&$orderby=start/dateTime%20{order}&$top=100"
    )


async def fetch_agenda(
    start_iso: str | None = None, end_iso: str | None = None
) -> tuple[bool, list[dict[str, Any]], str | None]:
    """Return (available, events, detail) for the window. Never raises.

    ``start_iso``/``end_iso`` are ISO-8601 UTC bounds; the caller passes the
    user's *local* day so the agenda matches their calendar day. Falls back to
    the UTC day when omitted.
    """
    manager = get_mcp_client_manager()
    try:
        bundle = await manager.acquire([WORKIQ_SERVER])
    except Exception as exc:  # pragma: no cover - defensive
        logger.info("WorkIQ acquire failed: %s", exc)
        return False, [], f"WorkIQ is unavailable: {exc}"

    try:
        if WORKIQ_SERVER not in bundle.workers:
            detail = (
                bundle.unavailable[0][1]
                if bundle.unavailable
                else "WorkIQ (Microsoft 365) is not enabled. Turn it on in Settings → MCP."
            )
            return False, [], detail

        tool_names = {t.name for t in bundle.tools if t.server == WORKIQ_SERVER}
        start = _sanitize_iso(start_iso)
        end = _sanitize_iso(end_iso)
        if not start or not end:
            day = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
            start = f"{day:%Y-%m-%dT%H:%M:%SZ}"
            end = f"{day + timedelta(days=1):%Y-%m-%dT%H:%M:%SZ}"
        # Two windows, so a busy past week can't push today's and upcoming
        # meetings out of the 100-row page: now onwards (soonest first) and the
        # past (newest first, so a cut drops the oldest).
        now_iso = f"{utcnow():%Y-%m-%dT%H:%M:%SZ}"
        windows: list[tuple[str, str, str]] = []
        if end > now_iso:
            windows.append((max(start, now_iso), end, "asc"))
        if start < now_iso:
            windows.append((start, min(now_iso, end), "desc"))
        raw: list[dict[str, Any]] = []
        for w_start, w_end, order in windows:
            path = _calendar_path(w_start, w_end, order)
            try:
                if "fetch" in tool_names:
                    result = await bundle.call_tool(WORKIQ_SERVER, "fetch", {"entityUrls": [path]})
                elif "call_function" in tool_names:
                    result = await bundle.call_tool(
                        WORKIQ_SERVER, "call_function", {"functionUrl": path}
                    )
                else:
                    return False, [], "WorkIQ doesn't expose a calendar tool."
            except Exception as exc:
                logger.info("WorkIQ agenda call failed: %s", exc)
                return False, [], f"Couldn't read the agenda: {exc}"
            raw.extend(_events_from(_result_to_json(result)))
        # An event running across "now" shows up in both windows: keep one.
        unique = {(e.get("id"), str((e.get("start") or {}).get("dateTime"))): e for e in raw}
        events = [_normalize_event(e) for e in unique.values()]
        events.sort(key=lambda e: e["start"] or "")
        return True, events, None
    finally:
        if bundle.ephemeral:
            await bundle.aclose()


def _body_from(data: Any) -> str | None:
    """Pull ``body.content`` from a single-event Graph payload, unwrapping the
    WorkIQ ``{"results": [{"data": …}]}`` envelope when present."""
    if isinstance(data, dict) and isinstance(data.get("results"), list):
        for res in data["results"]:
            if isinstance(res, dict) and res.get("statusCode") in (None, 200):
                found = _body_from(res.get("data"))
                if found:
                    return found
        return None
    if isinstance(data, list):
        return _body_from(data[0]) if data else None
    body = data.get("body") if isinstance(data, dict) else None
    if isinstance(body, dict) and isinstance(body.get("content"), str):
        return body["content"][:_BODY_MAX_CHARS] or None
    return None


async def fetch_event_body(event_id: str) -> str | None:
    """Return one calendar event's HTML body via WorkIQ, or ``None``. Never raises."""
    if not event_id.strip():
        return None
    manager = get_mcp_client_manager()
    try:
        bundle = await manager.acquire([WORKIQ_SERVER])
    except Exception as exc:  # pragma: no cover - defensive
        logger.info("WorkIQ acquire failed: %s", exc)
        return None

    try:
        tool_names = {t.name for t in bundle.tools if t.server == WORKIQ_SERVER}
        if WORKIQ_SERVER not in bundle.workers or "fetch" not in tool_names:
            return None
        path = f"/me/events/{quote(event_id.strip(), safe='')}?$select=body"
        try:
            result = await bundle.call_tool(WORKIQ_SERVER, "fetch", {"entityUrls": [path]})
        except Exception as exc:
            logger.info("WorkIQ event body fetch failed: %s", exc)
            return None
        return _body_from(_result_to_json(result))
    finally:
        if bundle.ephemeral:
            await bundle.aclose()

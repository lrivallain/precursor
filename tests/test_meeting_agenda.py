"""WorkIQ agenda fetching and parsing (``services/meeting_agenda``)."""

from __future__ import annotations


def test_agenda_parser_unwraps_workiq_envelope() -> None:
    from precursor.backend.services.meeting_agenda import _events_from, _normalize_event

    payload = {
        "results": [
            {
                "data": {
                    "value": [
                        {
                            "id": "e1",
                            "subject": "Café du matin",
                            "isOnlineMeeting": True,
                            "start": {"dateTime": "2026-07-12T06:45:00.0000000", "timeZone": "UTC"},
                            "end": {"dateTime": "2026-07-12T07:00:00.0000000", "timeZone": "UTC"},
                            "organizer": {"emailAddress": {"name": "Ludovic", "address": "l@x"}},
                            "attendees": [
                                {"emailAddress": {"name": "Mickaël", "address": "m@x"}},
                            ],
                        }
                    ]
                },
                "statusCode": 200,
            }
        ],
        "note": "Results limited to 50 items per collection.",
    }
    raws = _events_from(payload)
    assert len(raws) == 1
    ev = _normalize_event(raws[0])
    assert ev["subject"] == "Café du matin"
    assert ev["start"] == "2026-07-12T06:45:00.000Z"
    assert ev["organizer"] == "Ludovic"
    assert ev["attendees"] == [{"name": "Mickaël", "email": "m@x"}]

    # Non-200 results are skipped.
    assert _events_from({"results": [{"data": {}, "statusCode": 400, "error": "denied"}]}) == []


def _fake_agenda_workiq(monkeypatch, respond):  # type: ignore[no-untyped-def]
    """Point ``meeting_agenda`` at a fake WorkIQ whose ``fetch`` calls ``respond(path)``."""
    from mcp.types import CallToolResult

    import precursor.backend.services.meeting_agenda as agenda

    class _Tool:
        name = "fetch"
        server = "workiq"

    class _Bundle:
        def __init__(self) -> None:
            self.workers = {"workiq": object()}
            self.tools = [_Tool()]
            self.unavailable: list[tuple[str, str]] = []
            self.ephemeral = False
            self.paths: list[str] = []

        async def call_tool(self, server: str, name: str, args: dict) -> object:  # type: ignore[type-arg]
            path = args["entityUrls"][0]
            self.paths.append(path)
            return CallToolResult(content=[], structured_content=respond(path))

    bundle = _Bundle()

    class _Manager:
        async def acquire(self, names, **kwargs):  # type: ignore[no-untyped-def]
            return bundle

    monkeypatch.setattr(agenda, "get_mcp_client_manager", lambda: _Manager())
    return bundle


def test_agenda_list_omits_full_body(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import asyncio

    from precursor.backend.services.meeting_agenda import fetch_agenda

    event = {"id": "e1", "subject": "Sync", "bodyPreview": "Hello", "body": {"content": "<p/>"}}
    bundle = _fake_agenda_workiq(
        monkeypatch, lambda _p: {"results": [{"data": {"value": [event]}, "statusCode": 200}]}
    )
    available, events, detail = asyncio.run(
        fetch_agenda("2026-09-22T22:00:00.000Z", "2026-09-30T22:00:00.000Z")
    )
    assert (available, detail) == (True, None)
    # A week of HTML bodies overflows one MCP response: select the preview only.
    select = bundle.paths[0].split("$select=")[1].split("&")[0].split(",")
    assert "bodyPreview" in select and "body" not in select
    assert events[0]["body_preview"] == "Hello"
    assert "body" not in events[0]


def test_agenda_fetches_upcoming_and_past_separately(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import asyncio
    from datetime import UTC, datetime

    import precursor.backend.services.meeting_agenda as agenda

    now = datetime(2026, 12, 14, 10, 0, 0, tzinfo=UTC)
    monkeypatch.setattr(agenda, "utcnow", lambda: now)

    def respond(path: str) -> dict:  # type: ignore[type-arg]
        # The same running meeting comes back from both windows, with a string
        # start (a supported shape) rather than a Graph dateTimeTimeZone.
        running = {"id": "run", "subject": "run", "start": "2026-12-14T09:30:00Z"}
        extra = {"id": "future" if "%20asc" in path else "old", "subject": "x"}
        return {"results": [{"data": {"value": [running, extra]}, "statusCode": 200}]}

    bundle = _fake_agenda_workiq(monkeypatch, respond)
    _, events, _ = asyncio.run(agenda.fetch_agenda("2026-12-07T00:00:00Z", "2026-12-15T00:00:00Z"))
    # A busy past can't crowd out what's current or upcoming: one call each.
    assert len(bundle.paths) == 2
    upcoming, past = bundle.paths
    assert "startDateTime=2026-12-14T10:00:00Z&endDateTime=2026-12-15T00:00:00Z" in upcoming
    assert "%20asc" in upcoming
    assert "startDateTime=2026-12-07T00:00:00Z&endDateTime=2026-12-14T10:00:00Z" in past
    assert "%20desc" in past
    assert sorted(e["id"] for e in events) == ["future", "old", "run"]


def test_fetch_event_body_unwraps_single_event(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import asyncio

    from precursor.backend.services.meeting_agenda import fetch_event_body

    bundle = _fake_agenda_workiq(
        monkeypatch,
        lambda _p: {
            "results": [
                {"data": {"id": "a/b=", "body": {"content": "<p>x</p>"}}, "statusCode": 200}
            ]
        },
    )
    assert asyncio.run(fetch_event_body("a/b=")) == "<p>x</p>"
    assert bundle.paths == ["/me/events/a%2Fb%3D?$select=body"]

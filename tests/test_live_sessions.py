"""Live meeting assistant API tests — session CRUD lifecycle.

Phase 1 covers the session lifecycle only (create / list / get / update /
delete) plus the optional topic link. Transcript ingestion, live analysis, and
summary attachment are exercised in later phases.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from precursor.backend.main import create_app
from precursor.backend.services.llm import one_shot


def test_meeting_session_crud_lifecycle() -> None:
    app = create_app()
    with TestClient(app) as client:
        # Create with no topic and no title — server generates a dated title.
        created = client.post("/api/live", json={})
        assert created.status_code == 201
        body = created.json()
        sid = body["id"]
        assert body["status"] == "active"
        assert body["slug"]
        assert body["title"]
        assert body["topic_id"] is None
        assert body["ended_at"] is None

        # It shows up in the list.
        listing = client.get("/api/live")
        assert listing.status_code == 200
        assert any(s["id"] == sid for s in listing.json())

        # Fetch by id.
        got = client.get(f"/api/live/{sid}")
        assert got.status_code == 200
        assert got.json()["id"] == sid

        # Rename + set language.
        patched = client.patch(
            f"/api/live/{sid}", json={"title": "Sprint sync", "language": "fr-FR"}
        )
        assert patched.status_code == 200
        assert patched.json()["title"] == "Sprint sync"
        assert patched.json()["language"] == "fr-FR"

        # Ending the session stamps ended_at.
        ended = client.patch(f"/api/live/{sid}", json={"status": "ended"})
        assert ended.status_code == 200
        assert ended.json()["status"] == "ended"
        assert ended.json()["ended_at"] is not None

        # Delete.
        deleted = client.delete(f"/api/live/{sid}")
        assert deleted.status_code == 204
        assert client.get(f"/api/live/{sid}").status_code == 404


def test_meeting_session_topic_link_and_validation() -> None:
    app = create_app()
    with TestClient(app) as client:
        topic = client.post("/api/topics", json={"title": "Context topic"})
        assert topic.status_code in (200, 201)
        tid = topic.json()["id"]

        # Attaching an existing topic works.
        created = client.post("/api/live", json={"title": "Kickoff", "topic_id": tid})
        assert created.status_code == 201
        assert created.json()["topic_id"] == tid

        # A non-existent topic is rejected.
        bad = client.post("/api/live", json={"topic_id": 999_999})
        assert bad.status_code == 400

        # Detaching the topic (null) is allowed.
        sid = created.json()["id"]
        detached = client.patch(f"/api/live/{sid}", json={"topic_id": None})
        assert detached.status_code == 200
        assert detached.json()["topic_id"] is None


def test_meeting_session_archive_lifecycle() -> None:
    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Archivable"}).json()["id"]

        # Archive it: gone from the main list, present in the archived list.
        archived = client.post(f"/api/live/{sid}/archive")
        assert archived.status_code == 200
        assert archived.json()["archived_at"] is not None
        assert all(s["id"] != sid for s in client.get("/api/live").json())
        assert any(s["id"] == sid for s in client.get("/api/live/archived").json())

        # Archiving again is idempotent.
        assert client.post(f"/api/live/{sid}/archive").status_code == 200

        # Restore it: back in the main list, gone from the archived list.
        restored = client.post(f"/api/live/{sid}/unarchive")
        assert restored.status_code == 200
        assert restored.json()["archived_at"] is None
        assert any(s["id"] == sid for s in client.get("/api/live").json())
        assert all(s["id"] != sid for s in client.get("/api/live/archived").json())

        # Unknown ids 404 on both actions.
        assert client.post("/api/live/999999/archive").status_code == 404
        assert client.post("/api/live/999999/unarchive").status_code == 404


def test_meeting_session_slugs_are_unique() -> None:
    app = create_app()
    with TestClient(app) as client:
        a = client.post("/api/live", json={"title": "Standup"})
        b = client.post("/api/live", json={"title": "Standup"})
        assert a.status_code == b.status_code == 201
        assert a.json()["slug"] != b.json()["slug"]


def test_meeting_segments_append_and_list() -> None:
    app = create_app()
    with TestClient(app) as client:
        created = client.post("/api/live", json={"title": "Transcript test"})
        sid = created.json()["id"]
        assert created.json()["started_at"] is None

        # Append two diarized phrases.
        seg1 = client.post(
            f"/api/live/{sid}/segments",
            json={"text": "Bonjour", "speaker_label": "Guest-1", "offset_ms": 0},
        )
        assert seg1.status_code == 201
        assert seg1.json()["speaker_label"] == "Guest-1"
        assert seg1.json()["text"] == "Bonjour"

        client.post(
            f"/api/live/{sid}/segments",
            json={"text": "Salut", "speaker_label": "Guest-2", "offset_ms": 1500},
        )

        # The first segment stamps started_at on the session.
        assert client.get(f"/api/live/{sid}").json()["started_at"] is not None

        listing = client.get(f"/api/live/{sid}/segments")
        assert listing.status_code == 200
        rows = listing.json()
        assert [r["text"] for r in rows] == ["Bonjour", "Salut"]
        assert [r["speaker_label"] for r in rows] == ["Guest-1", "Guest-2"]

        # Deleting the session cascades to its segments (404 on the list).
        assert client.delete(f"/api/live/{sid}").status_code == 204
        assert client.get(f"/api/live/{sid}/segments").status_code == 404


def test_meeting_segments_reject_unknown_session() -> None:
    app = create_app()
    with TestClient(app) as client:
        assert client.get("/api/live/999999/segments").status_code == 404
        assert client.post("/api/live/999999/segments", json={"text": "x"}).status_code == 404


def test_meeting_segment_update_text() -> None:
    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Edit test"}).json()["id"]
        seg = client.post(
            f"/api/live/{sid}/segments",
            json={"text": "Their going", "speaker_label": "Guest-1", "offset_ms": 0},
        ).json()

        # Correct the mistaken words; label and offset are preserved.
        edited = client.patch(
            f"/api/live/{sid}/segments/{seg['id']}",
            json={"text": "  They're going  "},
        )
        assert edited.status_code == 200
        body = edited.json()
        assert body["text"] == "They're going"
        assert body["speaker_label"] == "Guest-1"
        assert body["offset_ms"] == 0

        # Persisted on the session's transcript.
        rows = client.get(f"/api/live/{sid}/segments").json()
        assert [r["text"] for r in rows] == ["They're going"]

        # Unknown segment / session and empty text are rejected.
        assert (
            client.patch(f"/api/live/{sid}/segments/999999", json={"text": "x"}).status_code == 404
        )
        assert (
            client.patch(f"/api/live/999999/segments/{seg['id']}", json={"text": "x"}).status_code
            == 404
        )
        assert (
            client.patch(f"/api/live/{sid}/segments/{seg['id']}", json={"text": "   "}).status_code
            == 400
        )


def test_meeting_segment_update_rejects_cross_session() -> None:
    app = create_app()
    with TestClient(app) as client:
        sid_a = client.post("/api/live", json={"title": "A"}).json()["id"]
        sid_b = client.post("/api/live", json={"title": "B"}).json()["id"]
        seg = client.post(f"/api/live/{sid_a}/segments", json={"text": "hi"}).json()
        # A segment can't be edited through a different session's path.
        assert (
            client.patch(f"/api/live/{sid_b}/segments/{seg['id']}", json={"text": "no"}).status_code
            == 404
        )


def test_parse_insights_tolerates_fences_and_junk() -> None:
    from precursor.backend.services.meeting_analysis import _parse_insights

    good = '{"insights": [{"kind": "action_item", "content": "Ship the fix"}]}'
    assert _parse_insights(good)[0] == [("action_item", "Ship the fix")]

    fenced = "```json\n" + good + "\n```"
    assert _parse_insights(fenced)[0] == [("action_item", "Ship the fix")]

    prose = "Here you go:\n" + good + "\nHope that helps!"
    assert _parse_insights(prose)[0] == [("action_item", "Ship the fix")]

    # Unknown kinds are dropped; empty content is dropped.
    mixed = '{"insights": [{"kind":"bogus","content":"x"},{"kind":"risk","content":""}]}'
    assert _parse_insights(mixed)[0] == []

    assert _parse_insights("not json at all")[0] == []


def test_meeting_analyze_persists_snapshot(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from precursor.backend.services.llm.base import TextDeltaEvent, UsageEvent

    class _FakeProvider:
        name = "fake"

        async def stream_chat_with_tools(self, **_kwargs):  # type: ignore[no-untyped-def]
            payload = (
                '{"insights": ['
                '{"kind": "decision", "content": "Use Postgres"},'
                '{"kind": "action_item", "content": "Draft the schema"}],'
                '"help": true, "suggestion": "Consider connection pooling"}'
            )
            yield TextDeltaEvent(content=payload)
            yield UsageEvent(prompt_tokens=1, completion_tokens=1, total_tokens=2)

    async def _fake_get_provider(_session, **_kwargs):  # type: ignore[no-untyped-def]
        return _FakeProvider()

    monkeypatch.setattr(one_shot, "get_llm_provider", _fake_get_provider)

    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Analyze"}).json()["id"]
        # No transcript yet => analyze is a no-op.
        empty = client.post(f"/api/live/{sid}/analyze").json()
        assert empty["insights"] == []
        assert empty["suggestion"] == ""

        client.post(f"/api/live/{sid}/segments", json={"text": "Let's use Postgres"})
        result = client.post(f"/api/live/{sid}/analyze")
        assert result.status_code == 200
        body = result.json()
        kinds = {i["kind"] for i in body["insights"]}
        assert kinds == {"decision", "action_item"}
        # The proactive suggestion rides along on the same pass.
        assert body["suggestion"] == "Consider connection pooling"

        # Insights are replaced + de-duplicated: re-analysing the same content
        # swaps in a fresh snapshot without growing the set.
        assert len(client.get(f"/api/live/{sid}/insights").json()) == 2
        assert len(client.post(f"/api/live/{sid}/analyze").json()["insights"]) == 2


def test_meeting_analyze_replaces_across_runs(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from precursor.backend.services.llm.base import TextDeltaEvent, UsageEvent

    payloads = iter(
        [
            '{"insights": [{"kind": "decision", "content": "Use Postgres"}], "help": false, "suggestion": ""}',
            # A later run surfaces a different insight; it replaces the first.
            '{"insights": [{"kind": "risk", "content": "Tight deadline"}], "help": false, "suggestion": ""}',
            # An empty run must keep the previous snapshot (no blank period).
            '{"insights": [], "help": false, "suggestion": ""}',
        ]
    )

    class _SeqProvider:
        name = "fake"

        async def stream_chat_with_tools(self, **_kwargs):  # type: ignore[no-untyped-def]
            yield TextDeltaEvent(content=next(payloads))
            yield UsageEvent(prompt_tokens=1, completion_tokens=1, total_tokens=2)

    async def _prov(_session, **_kwargs):  # type: ignore[no-untyped-def]
        return _SeqProvider()

    monkeypatch.setattr(one_shot, "get_llm_provider", _prov)

    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Replace"}).json()["id"]
        client.post(f"/api/live/{sid}/segments", json={"text": "hi"})
        first = client.post(f"/api/live/{sid}/analyze").json()["insights"]
        assert {i["content"] for i in first} == {"Use Postgres"}
        second = client.post(f"/api/live/{sid}/analyze").json()["insights"]
        # The new snapshot replaces the earlier one entirely.
        assert {i["content"] for i in second} == {"Tight deadline"}
        third = client.post(f"/api/live/{sid}/analyze").json()["insights"]
        # An empty pass keeps the prior snapshot instead of blanking it.
        assert {i["content"] for i in third} == {"Tight deadline"}


def test_live_analysis_and_translation_bill_the_attached_topic(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Like the recap, live calls land in the ledger against the session's topic."""
    import asyncio

    from sqlalchemy import select

    from precursor.backend.db import SessionLocal
    from precursor.backend.models import UsageRecord
    from precursor.backend.services.llm.base import TextDeltaEvent, UsageEvent

    class _Provider:
        name = "fake"

        async def stream_chat_with_tools(self, **_kwargs):  # type: ignore[no-untyped-def]
            yield TextDeltaEvent(content='{"insights": [], "help": false, "suggestion": ""}')
            yield UsageEvent(prompt_tokens=1, completion_tokens=1, total_tokens=2)

    async def _prov(_session, **_kwargs):  # type: ignore[no-untyped-def]
        return _Provider()

    monkeypatch.setattr(one_shot, "get_llm_provider", _prov)

    async def _sources(topic_id: int) -> list[str]:
        async with SessionLocal() as session:
            rows = await session.scalars(
                select(UsageRecord.source)
                .where(UsageRecord.topic_id == topic_id)
                .order_by(UsageRecord.id)
            )
            return list(rows)

    app = create_app()
    with TestClient(app) as client:
        tid = client.post("/api/topics", json={"title": "Billed"}).json()["id"]
        sid = client.post("/api/live", json={"title": "Bill", "topic_id": tid}).json()["id"]
        client.post(f"/api/live/{sid}/segments", json={"text": "hello"})
        assert client.post(f"/api/live/{sid}/analyze").status_code == 200
        assert (
            client.post(
                f"/api/live/{sid}/translate", json={"target_lang": "fr", "texts": ["hello"]}
            ).status_code
            == 200
        )
        assert asyncio.run(_sources(tid)) == ["/live-analysis", "/live-translate"]


def test_meeting_ask_streams_answer() -> None:
    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Ask"}).json()["id"]
        client.post(f"/api/live/{sid}/segments", json={"text": "We discussed pricing"})
        with client.stream(
            "POST", f"/api/live/{sid}/ask", json={"question": "What was discussed?"}
        ) as resp:
            assert resp.status_code == 200
            body = "".join(resp.iter_text())
        assert "event: token" in body
        assert "event: done" in body

        # The live Q&A round-trip is metered into the global usage ledger even
        # though the exchange is never persisted as a message.
        stats = client.get("/api/stats/usage").json()
        assert stats["totals"]["message_count"] >= 1
        assert stats["totals"]["total_tokens"] > 0


def test_meeting_summary_generate_and_post() -> None:
    app = create_app()
    with TestClient(app) as client:
        topic = client.post("/api/topics", json={"title": "Roadmap"})
        tid = topic.json()["id"]
        sid = client.post("/api/live", json={"title": "Recap", "topic_id": tid}).json()["id"]

        # Nothing recorded yet → 400.
        assert client.post(f"/api/live/{sid}/summary").status_code == 400

        client.post(f"/api/live/{sid}/segments", json={"text": "We shipped the API"})
        gen = client.post(f"/api/live/{sid}/summary")
        assert gen.status_code == 200
        assert isinstance(gen.json()["summary"], str) and gen.json()["summary"]

        # The recap is persisted on the session so a reopen shows it without
        # regenerating; it isn't posted yet.
        reopened = client.get(f"/api/live/{sid}").json()
        assert reopened["summary"] == gen.json()["summary"]
        assert reopened["summary_posted_at"] is None
        assert reopened["summary_posted_topic_id"] is None

        # Post the summary into the linked topic → a new assistant message.
        posted = client.post(
            f"/api/live/{sid}/summary/post", json={"summary": "## Summary\nAll good."}
        )
        assert posted.status_code == 201
        assert posted.json()["topic_id"] == tid
        assert posted.json()["posted_at"]
        msgs = client.get(f"/api/topics/{tid}/messages").json()
        assert any("Meeting summary" in m["content"] for m in msgs)

        # Posting stamps when/where the recap landed and stores the posted text.
        after = client.get(f"/api/live/{sid}").json()
        assert after["summary_posted_at"] is not None
        assert after["summary_posted_topic_id"] == tid
        assert after["summary"] == "## Summary\nAll good."


def test_parse_vtt_speaker_attribution() -> None:
    from precursor.backend.services.meeting_transcript import parse_vtt

    vtt = (
        "WEBVTT\n\n"
        "0\n00:00:01.000 --> 00:00:03.000\n<v Alex Kim>Hello everyone.</v>\n\n"
        "1\n00:00:03.000 --> 00:00:05.000\n<v Alex Kim>Let's begin.</v>\n\n"
        "2\n00:00:05.000 --> 00:00:07.000\n<v Sam Lee>Sounds good.</v>\n"
    )
    out = parse_vtt(vtt)
    # Same-speaker cues are merged into one turn; timing lines are dropped.
    assert out == "Alex Kim: Hello everyone. Let's begin.\nSam Lee: Sounds good."


def test_summarize_from_transcript(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import precursor.backend.routers.live as live_router

    seen: list[object] = []

    async def _fake_transcript(external_meeting, transcript_ids=None):  # type: ignore[no-untyped-def]
        seen.append(transcript_ids)
        return True, "Alex Kim: We agreed to ship on Friday.\nSam Lee: I'll own the release.", None

    monkeypatch.setattr(live_router, "fetch_meeting_transcript", _fake_transcript)

    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Teams"}).json()["id"]

        # No meeting linked yet → 400.
        assert client.post(f"/api/live/{sid}/summary/from-transcript").status_code == 400

        client.post(
            f"/api/live/{sid}/meeting",
            json={
                "subject": "Sprint review",
                "is_online": True,
                "join_url": "https://teams.microsoft.com/l/meetup-join/xyz",
            },
        )
        res = client.post(f"/api/live/{sid}/summary/from-transcript")
        assert res.status_code == 200
        assert isinstance(res.json()["summary"], str) and res.json()["summary"]
        # No explicit selection → the service picks the session itself.
        assert seen[-1] is None
        assert res.json()["transcript_ids"] == []

        # A user selection is forwarded verbatim and echoed back.
        res = client.post(
            f"/api/live/{sid}/summary/from-transcript",
            json={"transcript_ids": ["T1", "T2"]},
        )
        assert res.status_code == 200
        assert seen[-1] == ["T1", "T2"]
        assert res.json()["transcript_ids"] == ["T1", "T2"]

        # The transcript-derived recap is persisted like the normal summary.
        assert client.get(f"/api/live/{sid}").json()["summary"] == res.json()["summary"]


def test_summarize_from_transcript_unavailable(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import precursor.backend.routers.live as live_router

    async def _fake_transcript(external_meeting, transcript_ids=None):  # type: ignore[no-untyped-def]
        return False, "", "No transcript is published for this meeting yet."

    monkeypatch.setattr(live_router, "fetch_meeting_transcript", _fake_transcript)

    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Teams"}).json()["id"]
        client.post(
            f"/api/live/{sid}/meeting",
            json={"subject": "Sprint review", "is_online": True, "join_url": "https://x"},
        )
        res = client.post(f"/api/live/{sid}/summary/from-transcript")
        assert res.status_code == 400
        assert "transcript" in res.json()["detail"].lower()


def _install_fake_workiq(monkeypatch, transcripts, contents):  # type: ignore[no-untyped-def]
    """Point the MCP client manager at a fake WorkIQ that answers Graph fetches.

    ``transcripts`` are the raw rows the transcripts collection returns;
    ``contents`` maps a transcript id to the words its VTT carries. Returns the
    bundle so a test can assert on the request paths it saw.
    """
    from mcp.types import CallToolResult

    import precursor.backend.services.mcp.client as mcp_client

    def _result(data: object) -> CallToolResult:
        return CallToolResult(content=[], structured_content=data)

    class _Tool:
        def __init__(self, name: str) -> None:
            self.name = name
            self.server = "workiq"

    class _Bundle:
        def __init__(self) -> None:
            self.workers = {"workiq": object()}
            self.tools = [_Tool("fetch")]
            self.unavailable: list[tuple[str, str]] = []
            self.ephemeral = False
            self.paths: list[str] = []

        async def call_tool(self, server: str, name: str, args: dict) -> object:  # type: ignore[type-arg]
            path = args["entityUrls"][0]
            self.paths.append(path)
            # Simulate Graph rejecting $orderby on the transcripts collection.
            if "$orderby" in path:
                return _result({"results": [{"data": None, "statusCode": 400}]})
            if "/transcripts/" in path and "/content" in path:
                tid = path.split("/transcripts/")[1].split("/")[0]
                spoken = contents.get(tid, tid)
                vtt = f"WEBVTT\n\n00:00:00.000 --> 00:00:02.000\n<v Alex>{spoken}</v>"
                return _result({"results": [{"data": vtt, "statusCode": 200}]})
            if path.endswith("/transcripts"):
                return _result(
                    {"results": [{"data": {"value": list(transcripts)}, "statusCode": 200}]}
                )
            if "onlineMeetings?$filter" in path:
                return _result(
                    {"results": [{"data": {"value": [{"id": "MID"}]}, "statusCode": 200}]}
                )
            return _result({"results": [{"data": None, "statusCode": 404}]})

        async def aclose(self) -> None:
            return None

    bundle = _Bundle()

    class _Manager:
        async def acquire(self, names, **kwargs):  # type: ignore[no-untyped-def]
            return bundle

        async def aclose(self) -> None:  # the app's shutdown closes the manager
            return None

    monkeypatch.setattr(mcp_client, "get_mcp_client_manager", lambda: _Manager())
    return bundle


# Two transcription sessions of one meeting ("Partie 1" / "Partie 2" in Teams).
_TWO_PARTS = [
    {
        "id": "T1",
        "createdDateTime": "2026-01-01T14:00:00Z",
        "endDateTime": "2026-01-01T14:30:00Z",
    },
    {
        "id": "T2",
        "createdDateTime": "2026-01-02T09:00:00Z",
        "endDateTime": "2026-01-02T10:15:00Z",
    },
]


def test_fetch_meeting_transcript_no_orderby_and_latest(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Regression: the transcripts collection rejects ``$orderby`` (Graph 400),
    so the service must list without it and sort client-side, picking the newest.
    """
    import asyncio

    from precursor.backend.services.meeting_transcript import fetch_meeting_transcript

    bundle = _install_fake_workiq(monkeypatch, _TWO_PARTS, {"T1": "older", "T2": "latest"})

    available, text, detail = asyncio.run(
        fetch_meeting_transcript({"join_url": "https://teams.microsoft.com/l/meetup-join/x"})
    )
    assert available is True, detail
    # Sorted client-side → the newest transcript (T2) is used.
    assert text == "Alex: latest"
    # The transcripts listing must not carry an $orderby (Graph rejects it).
    assert not any(p.endswith("/transcripts") and "$orderby" in p for p in bundle.paths)


def test_list_meeting_transcripts_reports_each_session_window(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """The picker needs start/end per transcription session, oldest first."""
    import asyncio

    from precursor.backend.services.meeting_transcript import list_meeting_transcripts

    _install_fake_workiq(monkeypatch, list(reversed(_TWO_PARTS)), {})

    available, parts, detail = asyncio.run(
        list_meeting_transcripts({"join_url": "https://teams.microsoft.com/l/meetup-join/x"})
    )
    assert available is True, detail
    assert [p.id for p in parts] == ["T1", "T2"]
    assert parts[0].created_at == "2026-01-01T14:00:00Z"
    assert parts[0].ended_at == "2026-01-01T14:30:00Z"
    assert parts[1].ended_at == "2026-01-02T10:15:00Z"


def test_list_meeting_transcripts_without_end_time(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """Older transcripts carry no ``endDateTime`` — the part must still list."""
    import asyncio

    from precursor.backend.services.meeting_transcript import list_meeting_transcripts

    _install_fake_workiq(monkeypatch, [{"id": "T9", "createdDateTime": "2026-02-02T08:00:00Z"}], {})

    available, parts, _ = asyncio.run(
        list_meeting_transcripts({"join_url": "https://teams.microsoft.com/l/meetup-join/x"})
    )
    assert available is True
    assert len(parts) == 1 and parts[0].ended_at is None


def test_fetch_meeting_transcript_joins_selected_parts(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """A meeting cut in two: both sessions are stitched in chronological order."""
    import asyncio

    from precursor.backend.services.meeting_transcript import fetch_meeting_transcript

    _install_fake_workiq(monkeypatch, _TWO_PARTS, {"T1": "first half", "T2": "second half"})

    # Selection order must not matter — the transcript follows the clock.
    available, text, detail = asyncio.run(
        fetch_meeting_transcript(
            {"join_url": "https://teams.microsoft.com/l/meetup-join/x"}, ["T2", "T1"]
        )
    )
    assert available is True, detail
    assert text == "Alex: first half\nAlex: second half"

    # Selecting one session yields only that one.
    _, only, _ = asyncio.run(
        fetch_meeting_transcript(
            {"join_url": "https://teams.microsoft.com/l/meetup-join/x"}, ["T1"]
        )
    )
    assert only == "Alex: first half"


def test_fetch_meeting_transcript_rejects_unknown_selection(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """A stale id from the picker fails closed rather than silently summarising
    the wrong session."""
    import asyncio

    from precursor.backend.services.meeting_transcript import fetch_meeting_transcript

    _install_fake_workiq(monkeypatch, _TWO_PARTS, {"T1": "a", "T2": "b"})

    available, text, detail = asyncio.run(
        fetch_meeting_transcript(
            {"join_url": "https://teams.microsoft.com/l/meetup-join/x"}, ["GONE"]
        )
    )
    assert available is False and text == ""
    assert detail is not None and "no longer available" in detail


def test_list_transcripts_endpoint(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    """``GET /api/live/{id}/transcripts`` powers the session picker."""
    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Teams"}).json()["id"]

        # No meeting linked yet → fail-closed with a reason, not an error.
        res = client.get(f"/api/live/{sid}/transcripts")
        assert res.status_code == 200
        assert res.json()["available"] is False
        assert res.json()["parts"] == []

        client.post(
            f"/api/live/{sid}/meeting",
            json={
                "subject": "Sprint review",
                "is_online": True,
                "join_url": "https://teams.microsoft.com/l/meetup-join/xyz",
            },
        )
        _install_fake_workiq(monkeypatch, _TWO_PARTS, {})
        body = client.get(f"/api/live/{sid}/transcripts").json()
        assert body["available"] is True
        assert [p["id"] for p in body["parts"]] == ["T1", "T2"]
        assert body["parts"][1]["created_at"] == "2026-01-02T09:00:00Z"
        assert body["parts"][1]["ended_at"] == "2026-01-02T10:15:00Z"


def test_link_meeting_persists_join_url() -> None:
    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Link"}).json()["id"]
        r = client.post(
            f"/api/live/{sid}/meeting",
            json={
                "subject": "Sprint review",
                "is_online": True,
                "join_url": "https://teams.microsoft.com/l/meetup-join/abc",
            },
        )
        assert r.status_code == 200
        # The join URL rides along so the transcript can be located later.
        assert r.json()["external_meeting"]["join_url"].endswith("/abc")


def test_meeting_summary_post_requires_topic() -> None:
    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "No topic"}).json()["id"]
        client.post(f"/api/live/{sid}/segments", json={"text": "hi"})
        resp = client.post(f"/api/live/{sid}/summary/post", json={"summary": "x"})
        assert resp.status_code == 400


def test_meeting_summary_post_mirrors_to_linked_issue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When the topic carries a GitHub issue, posting also comments there."""
    from precursor.backend.routers import live as live_router

    posted_comments: list[tuple[str, int, str]] = []

    class _FakeClient:
        def __init__(self, *, token: str) -> None:
            self.token = token

        async def aclose(self) -> None:
            return None

        async def add_issue_comment(self, repo: str, number: int, body: str) -> dict[str, str]:
            posted_comments.append((repo, number, body))
            return {"url": f"https://github.com/{repo}/issues/{number}#c1"}

    async def _enabled(_session: object) -> bool:
        return True

    async def _repo(_session: object, _topic: object) -> str:
        return "acme/app"

    async def _token(_session: object) -> str:
        return "tok"

    monkeypatch.setattr(live_router, "GitHubClient", _FakeClient)
    monkeypatch.setattr(live_router, "resolve_issue_associations_enabled", _enabled)
    monkeypatch.setattr(live_router, "resolve_topic_github_repo", _repo)
    monkeypatch.setattr(live_router, "resolve_github_token", _token)

    app = create_app()
    with TestClient(app) as client:
        tid = client.post("/api/topics", json={"title": "Roadmap"}).json()["id"]
        client.patch(
            f"/api/topics/{tid}",
            json={"github_repo": "acme/app", "github_issue_number": 42},
        )
        sid = client.post("/api/live", json={"title": "Recap", "topic_id": tid}).json()["id"]
        client.post(f"/api/live/{sid}/segments", json={"text": "We shipped the API"})

        posted = client.post(
            f"/api/live/{sid}/summary/post", json={"summary": "## Summary\nAll good."}
        )
        assert posted.status_code == 201
        data = posted.json()
        assert data["issue_number"] == 42
        assert data["issue_comment_url"] == "https://github.com/acme/app/issues/42#c1"

        # The comment reached GitHub with the recap body.
        assert len(posted_comments) == 1
        repo, number, body = posted_comments[0]
        assert repo == "acme/app"
        assert number == 42
        assert "Meeting summary" in body


def test_live_enabled_setting_roundtrips() -> None:
    app = create_app()
    with TestClient(app) as client:
        assert client.get("/api/settings").json()["live_enabled"] is True
        client.put("/api/settings", json={"live_enabled": False})
        assert client.get("/api/settings").json()["live_enabled"] is False


def test_speaker_rename_maps_all_and_clears() -> None:
    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Diarized"}).json()["id"]
        assert client.get(f"/api/live/{sid}").json()["speaker_names"] == {}

        # Two phrases from the same raw diarization label.
        client.post(f"/api/live/{sid}/segments", json={"text": "Hi", "speaker_label": "Guest-2"})
        client.post(f"/api/live/{sid}/segments", json={"text": "Bye", "speaker_label": "Guest-2"})

        # Rename maps the label for the whole session (segments keep raw label).
        renamed = client.post(
            f"/api/live/{sid}/speakers", json={"label": "Guest-2", "name": "Thomas"}
        )
        assert renamed.status_code == 200
        assert renamed.json()["speaker_names"] == {"Guest-2": "Thomas"}

        # Raw labels are preserved on the segments (display applies the map).
        rows = client.get(f"/api/live/{sid}/segments").json()
        assert [r["speaker_label"] for r in rows] == ["Guest-2", "Guest-2"]

        # A future phrase with the same label inherits the name at display time.
        client.post(f"/api/live/{sid}/segments", json={"text": "Again", "speaker_label": "Guest-2"})
        assert client.get(f"/api/live/{sid}").json()["speaker_names"] == {"Guest-2": "Thomas"}

        # Clearing (empty name) removes the mapping.
        cleared = client.post(f"/api/live/{sid}/speakers", json={"label": "Guest-2", "name": ""})
        assert cleared.json()["speaker_names"] == {}


def test_display_label_scopes_by_run_prefix() -> None:
    from precursor.backend.services.meeting_analysis import display_label, strip_run_prefix

    # Un-named labels strip their "<run>:" prefix for display.
    assert strip_run_prefix("2:Guest-1") == "Guest-1"
    assert display_label("2:Guest-1", {}) == "Guest-1"
    # A rename is scoped to its own run: renaming run 1's Guest-2 does not
    # touch run 2's Guest-2 (a different voice after the diarization reset).
    names = {"1:Guest-2": "Thomas"}
    assert display_label("1:Guest-2", names) == "Thomas"
    assert display_label("2:Guest-2", names) == "Guest-2"
    # Legacy un-prefixed labels still resolve.
    assert display_label("Guest-3", {}) == "Guest-3"


def test_attendees_roundtrip_and_dedupe() -> None:
    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Attn"}).json()["id"]
        assert client.get(f"/api/live/{sid}").json()["attendees"] == []
        r = client.put(
            f"/api/live/{sid}/attendees",
            json={"attendees": ["Thomas", " ", "Marie", "Thomas"]},
        )
        assert r.status_code == 200
        assert r.json()["attendees"] == ["Thomas", "Marie"]


class _TextProvider:
    name = "fake"

    async def stream_chat_with_tools(self, **_kwargs):  # type: ignore[no-untyped-def]
        from precursor.backend.services.llm.base import TextDeltaEvent, UsageEvent

        yield TextDeltaEvent(content="## Context\n- It's about the roadmap.")
        yield UsageEvent(prompt_tokens=1, completion_tokens=1, total_tokens=2)


def test_topic_context_summary(monkeypatch) -> None:  # type: ignore[no-untyped-def]

    async def _fake_provider(_session, **_kwargs):  # type: ignore[no-untyped-def]
        return _TextProvider()

    monkeypatch.setattr(one_shot, "get_llm_provider", _fake_provider)

    app = create_app()
    with TestClient(app) as client:
        tid = client.post(
            "/api/topics", json={"title": "Roadmap", "description": "Plan Q3 work"}
        ).json()["id"]
        sid = client.post("/api/live", json={"title": "Ctx", "topic_id": tid}).json()["id"]

        res = client.post(f"/api/live/{sid}/topic-summary")
        assert res.status_code == 200
        assert "Context" in res.json()["summary"]

        # The summary is cached on the session so later opens reuse it instead
        # of re-summarizing.
        cached = client.get(f"/api/live/{sid}").json()["topic_summary"]
        assert "Context" in cached

        # Changing the attached topic invalidates the cache.
        tid2 = client.post("/api/topics", json={"title": "Other"}).json()["id"]
        upd = client.patch(f"/api/live/{sid}", json={"topic_id": tid2})
        assert upd.status_code == 200
        assert upd.json()["topic_summary"] is None

        # No topic → 400.
        sid2 = client.post("/api/live", json={"title": "NoTopic"}).json()["id"]
        assert client.post(f"/api/live/{sid2}/topic-summary").status_code == 400


def test_topic_summary_empty_conversation_returns_empty_not_error() -> None:
    """A topic with nothing to summarize is a normal state, not a 400 error."""
    app = create_app()
    with TestClient(app) as client:
        # Title-only topic: no description, no messages → nothing to summarize.
        tid = client.post("/api/topics", json={"title": "Blank"}).json()["id"]
        sid = client.post("/api/live", json={"title": "Ctx", "topic_id": tid}).json()["id"]
        res = client.post(f"/api/live/{sid}/topic-summary")
        assert res.status_code == 200
        assert res.json()["summary"] == ""
        # Nothing to cache → the session's summary stays null.
        assert client.get(f"/api/live/{sid}").json()["topic_summary"] is None


def test_agenda_endpoint(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import precursor.backend.routers.live as live_router

    async def _fake_agenda(start=None, end=None):  # type: ignore[no-untyped-def]
        return (
            True,
            [
                {
                    "id": "abc",
                    "subject": "Sprint review",
                    "start": "2026-07-12T09:00:00",
                    "end": "2026-07-12T10:00:00",
                    "organizer": "Marie",
                    "attendees": [
                        {"name": "Marie", "email": "m@x"},
                        {"name": "Thomas", "email": None},
                    ],
                    "is_online": True,
                }
            ],
            None,
        )

    monkeypatch.setattr(live_router, "fetch_agenda", _fake_agenda)

    app = create_app()
    with TestClient(app) as client:
        r = client.get("/api/live/m365/agenda")
        assert r.status_code == 200
        body = r.json()
        assert body["available"] is True
        assert body["events"][0]["subject"] == "Sprint review"


def test_link_meeting_does_not_add_invitees_to_attendees() -> None:
    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Link"}).json()["id"]
        client.put(f"/api/live/{sid}/attendees", json={"attendees": ["Marie"]})
        r = client.post(
            f"/api/live/{sid}/meeting",
            json={
                "subject": "Sprint review",
                "attendees": [{"name": "Marie"}, {"name": "Thomas"}],
                "is_online": True,
            },
        )
        assert r.status_code == 200
        body = r.json()
        # Invitees are NOT auto-added — only confirmed transcript speakers seed
        # the attendee list; the existing attendee is untouched.
        assert body["attendees"] == ["Marie"]
        assert body["external_meeting"]["subject"] == "Sprint review"


def test_rename_confirmed_speaker_seeds_attendees() -> None:
    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Confirm"}).json()["id"]
        client.post(f"/api/live/{sid}/segments", json={"text": "Hi", "speaker_label": "1:Guest-2"})
        renamed = client.post(
            f"/api/live/{sid}/speakers", json={"label": "1:Guest-2", "name": "Thomas"}
        )
        assert renamed.status_code == 200
        # Naming a speaker confirms them present → added to the attendee list.
        assert renamed.json()["attendees"] == ["Thomas"]


def test_post_meeting_details_to_topic() -> None:
    app = create_app()
    with TestClient(app) as client:
        tid = client.post("/api/topics", json={"title": "Roadmap"}).json()["id"]
        sid = client.post("/api/live", json={"title": "M", "topic_id": tid}).json()["id"]
        # No meeting linked yet → 400.
        assert client.post(f"/api/live/{sid}/meeting/post").status_code == 400
        client.post(
            f"/api/live/{sid}/meeting",
            json={
                "subject": "Sprint review",
                "organizer": "Marie",
                "attendees": [{"name": "Marie"}, {"name": "Thomas"}],
                # Graph's bodyPreview is truncated; the full body (HTML) has more.
                "body_preview": "Agenda: ship v2.",
                "body": "<html><body><p>Agenda: ship v2.</p><p>Then discuss the "
                "full roadmap in detail.</p></body></html>",
                "is_online": True,
            },
        )
        r = client.post(f"/api/live/{sid}/meeting/post")
        assert r.status_code == 201
        assert r.json()["topic_id"] == tid
        msgs = client.get(f"/api/topics/{tid}/messages").json()
        # The post uses the full body, not just the truncated preview.
        assert any(
            "Sprint review" in m["content"] and "roadmap in detail" in m["content"] for m in msgs
        )


def test_html_to_text_strips_tags_and_scripts() -> None:
    from precursor.backend.services.meeting_analysis import html_to_text

    out = html_to_text(
        "<html><head><style>p{color:red}</style></head><body>"
        "<p>Hello&nbsp;world</p><script>evil()</script><div>Line two</div></body></html>"
    )
    assert "Hello world" in out
    assert "Line two" in out
    assert "evil" not in out
    assert "color:red" not in out


def test_gc_keeps_meeting_attachment_blobs() -> None:
    import asyncio

    from precursor.backend.services.blob_store import gc_orphan_blobs

    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Att"}).json()["id"]
        png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
            b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        att = client.post(
            f"/api/live/{sid}/attachments", files={"file": ("shot.png", png, "image/png")}
        ).json()
        # The startup blob sweep must not delete meeting-note attachments.
        asyncio.run(gc_orphan_blobs())
        served = client.get(att["url"])
        assert served.status_code == 200, served.text


def test_post_summary_copies_attachments_to_topic() -> None:
    app = create_app()
    with TestClient(app) as client:
        tid = client.post("/api/topics", json={"title": "Roadmap"}).json()["id"]
        sid = client.post("/api/live", json={"title": "M", "topic_id": tid}).json()["id"]
        png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
            b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        att = client.post(
            f"/api/live/{sid}/attachments", files={"file": ("shot.png", png, "image/png")}
        ).json()
        summary = (
            f"## Notes\nAll good.\n\n## Attachments\n- ![shot](/api/live/attachments/{att['id']})"
        )
        r = client.post(f"/api/live/{sid}/summary/post", json={"summary": summary})
        assert r.status_code == 201
        msgs = client.get(f"/api/topics/{tid}/messages").json()
        posted = next(m for m in msgs if "Meeting summary" in m["content"])
        # The file was copied into the topic message's gallery…
        assert len(posted["attachments"]) == 1
        assert posted["attachments"][0]["original_filename"] == "shot.png"
        # …the copied attachment actually serves its bytes…
        served = client.get(f"/api/attachments/{posted['attachments'][0]['id']}")
        assert served.status_code == 200, served.text
        assert served.headers["content-type"].startswith("image/")
        # …and the raw live-URL reference was stripped from the body.
        assert "/api/live/attachments/" not in posted["content"]


def test_meeting_attachment_upload_and_serve() -> None:
    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Att"}).json()["id"]
        png = (
            b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01"
            b"\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01"
            b"\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82"
        )
        r = client.post(
            f"/api/live/{sid}/attachments",
            files={"file": ("shot.png", png, "image/png")},
        )
        assert r.status_code == 201
        body = r.json()
        assert body["is_image"] is True
        assert body["url"] == f"/api/live/attachments/{body['id']}"
        # The serve URL returns the bytes.
        served = client.get(body["url"])
        assert served.status_code == 200
        assert served.headers["content-type"].startswith("image/png")


def test_notes_persist_via_update() -> None:
    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "N"}).json()["id"]
        assert client.get(f"/api/live/{sid}").json()["notes"] == ""
        r = client.patch(f"/api/live/{sid}", json={"notes": "## Agenda\n- item one"})
        assert r.status_code == 200
        assert r.json()["notes"] == "## Agenda\n- item one"
        # Ending the session can carry a final notes payload.
        r = client.patch(f"/api/live/{sid}", json={"status": "ended", "notes": "final notes"})
        assert r.json()["status"] == "ended"
        assert r.json()["notes"] == "final notes"


def test_summary_autosaves_via_update() -> None:
    """Hand-edits to the recap persist without posting it to a topic."""
    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "S"}).json()["id"]
        assert client.get(f"/api/live/{sid}").json()["summary"] is None

        r = client.patch(f"/api/live/{sid}", json={"summary": "## Recap\n- decided X"})
        assert r.status_code == 200
        assert r.json()["summary"] == "## Recap\n- decided X"
        # Survives a fresh read (the reload case that used to drop the edit).
        assert client.get(f"/api/live/{sid}").json()["summary"] == "## Recap\n- decided X"

        # Ending the session can carry a final recap payload.
        r = client.patch(f"/api/live/{sid}", json={"status": "ended", "summary": "final recap"})
        assert r.json()["status"] == "ended"
        assert r.json()["summary"] == "final recap"

        # Clearing the editor nulls the column so the "no summary" state returns.
        assert client.patch(f"/api/live/{sid}", json={"summary": "   "}).json()["summary"] is None


def test_context_notes_add_remove_and_read() -> None:
    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Notes"}).json()["id"]
        assert client.get(f"/api/live/{sid}").json()["context_notes"] == []
        # Add (dedupes).
        client.post(f"/api/live/{sid}/context-notes", json={"text": "Use Redis for cache"})
        r = client.post(f"/api/live/{sid}/context-notes", json={"text": "Use Redis for cache"})
        assert r.json()["context_notes"] == ["Use Redis for cache"]
        client.post(f"/api/live/{sid}/context-notes", json={"text": "Deadline is Friday"})
        # Replace (used for removal).
        r = client.put(f"/api/live/{sid}/context-notes", json={"notes": ["Deadline is Friday"]})
        assert r.json()["context_notes"] == ["Deadline is Friday"]


def test_context_notes_text_helper() -> None:
    from precursor.backend.services.meeting_analysis import context_notes_text

    assert context_notes_text(None) == ""
    assert context_notes_text([]) == ""
    assert context_notes_text(["a", " ", "b"]) == "- a\n- b"


def test_unlink_meeting_clears_meeting_keeps_attendees() -> None:
    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Unlink"}).json()["id"]
        client.put(f"/api/live/{sid}/attendees", json={"attendees": ["Marie"]})
        client.post(
            f"/api/live/{sid}/meeting",
            json={"subject": "Standup", "attendees": [{"name": "Marie"}], "is_online": True},
        )
        r = client.delete(f"/api/live/{sid}/meeting")
        assert r.status_code == 200
        body = r.json()
        assert body["external_meeting"] is None
        assert body["attendees"] == ["Marie"]


def test_meeting_context_text_includes_body_preview() -> None:
    from precursor.backend.services.meeting_analysis import meeting_context_text

    assert meeting_context_text(None) == ""
    text = meeting_context_text(
        {
            "subject": "Roadmap sync",
            "organizer": "Ludovic",
            "attendees": [{"name": "Marie"}, {"name": "Thomas"}],
            "body_preview": "Discuss Q3 milestones and blockers.",
        }
    )
    assert "Roadmap sync" in text
    assert "Marie" in text
    assert "Q3 milestones" in text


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
    from datetime import timedelta

    from precursor.backend.clock import utcnow
    from precursor.backend.services.meeting_agenda import fetch_agenda

    def respond(path: str) -> dict:  # type: ignore[type-arg]
        ev = "future" if "asc" in path else "old"
        return {"results": [{"data": {"value": [{"id": ev, "subject": ev}]}, "statusCode": 200}]}

    bundle = _fake_agenda_workiq(monkeypatch, respond)
    now = utcnow()
    start = f"{now - timedelta(days=7):%Y-%m-%dT%H:%M:%SZ}"
    end = f"{now + timedelta(days=1):%Y-%m-%dT%H:%M:%SZ}"
    _, events, _ = asyncio.run(fetch_agenda(start, end))
    # A busy past can't crowd out what's current or upcoming: one call each.
    assert len(bundle.paths) == 2
    assert "%20asc" in bundle.paths[0] and "%20desc" in bundle.paths[1]
    assert {e["id"] for e in events} == {"future", "old"}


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


def test_link_meeting_fetches_missing_body(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import precursor.backend.routers.live as live_router

    calls: list[str] = []

    async def _fake_body(event_id: str) -> str | None:
        calls.append(event_id)
        return "<p>Agenda</p>" if event_id == "ok" else None

    monkeypatch.setattr(live_router, "fetch_event_body", _fake_body)
    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Body"}).json()["id"]
        r = client.post(f"/api/live/{sid}/meeting", json={"id": "ok", "subject": "S"})
        assert r.json()["external_meeting"]["body"] == "<p>Agenda</p>"
        # A failed fetch still links the meeting, just without a body.
        r = client.post(f"/api/live/{sid}/meeting", json={"id": "gone", "subject": "S"})
        assert r.status_code == 200
        assert r.json()["external_meeting"]["body"] is None
        # A body the client already has isn't re-fetched.
        client.post(f"/api/live/{sid}/meeting", json={"id": "x", "subject": "S", "body": "<b/>"})
    assert calls == ["ok", "gone"]


def test_ensure_chat_creates_and_reuses() -> None:
    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Chatty"}).json()["id"]
        assert client.get(f"/api/live/{sid}").json()["chat_id"] is None
        r1 = client.post(f"/api/live/{sid}/chat")
        assert r1.status_code == 200
        cid = r1.json()["id"]
        assert client.get(f"/api/live/{sid}").json()["chat_id"] == cid
        # Idempotent: a second call returns the same chat.
        assert client.post(f"/api/live/{sid}/chat").json()["id"] == cid


def test_live_chat_grounding_includes_context() -> None:
    import asyncio

    from precursor.backend.db import SessionLocal
    from precursor.backend.services.meeting_analysis import live_chat_grounding

    async def grounding_for(chat_id: int) -> str:
        async with SessionLocal() as s:
            return await live_chat_grounding(s, chat_id)

    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "G"}).json()["id"]
        chat = client.post(f"/api/live/{sid}/chat").json()
        client.post(
            f"/api/live/{sid}/segments",
            json={"text": "Discuss the budget", "speaker_label": "1:Guest-1"},
        )
        client.patch(f"/api/live/{sid}", json={"notes": "Remember the deadline"})

        text = asyncio.run(grounding_for(chat["id"]))
        assert "Discuss the budget" in text
        assert "Remember the deadline" in text
        # An unrelated chat id yields no grounding.
        assert asyncio.run(grounding_for(999999)) == ""


def test_session_features_default_dedupe_validate() -> None:
    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Feat"}).json()["id"]
        assert client.get(f"/api/live/{sid}").json()["features"] == ["insights", "notes"]
        r = client.patch(
            f"/api/live/{sid}",
            json={"features": ["insights", "insights", "bogus", "assistant", "translation"]},
        )
        assert r.status_code == 200
        assert r.json()["features"] == ["insights", "assistant", "translation"]


def test_translate(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    import precursor.backend.services.meeting_analysis as ma

    async def _prov(_session, **_kwargs):  # type: ignore[no-untyped-def]
        return _TextProvider()

    async def _model(_session, *, use_default=True):  # type: ignore[no-untyped-def]
        return "fake"

    async def _effort(_session):  # type: ignore[no-untyped-def]
        return None

    monkeypatch.setattr(one_shot, "get_llm_provider", _prov)
    monkeypatch.setattr(ma, "resolve_live_fast_model", _model)
    monkeypatch.setattr(ma, "resolve_live_reasoning_effort", _effort)

    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "T"}).json()["id"]
        # Translate 400s when there's nothing recorded.
        assert (
            client.post(f"/api/live/{sid}/translate", json={"target_lang": "fr"}).status_code == 400
        )
        client.post(
            f"/api/live/{sid}/segments", json={"text": "Bonjour", "speaker_label": "1:Guest-1"}
        )
        r = client.post(f"/api/live/{sid}/translate", json={"target_lang": "fr"})
        assert r.status_code == 200
        assert r.json()["text"]
        assert r.json()["target_lang"] == "fr"
        # Line mode: returns one translation per input line, aligned.
        lm = client.post(
            f"/api/live/{sid}/translate",
            json={"target_lang": "fr", "texts": ["Hello", "How are you"]},
        )
        assert lm.status_code == 200
        assert len(lm.json()["lines"]) == 2


def test_parse_insights_help_and_suggestion() -> None:
    from precursor.backend.services.meeting_analysis import _parse_insights

    rows, help_needed, sug = _parse_insights(
        '{"insights": [{"kind": "risk", "content": "Tight deadline"}], '
        '"help": true, "suggestion": "Cut scope to the MVP"}'
    )
    assert rows == [("risk", "Tight deadline")]
    assert help_needed is True
    assert sug == "Cut scope to the MVP"
    # help=true but empty suggestion → not actionable.
    assert _parse_insights('{"insights": [], "help": true, "suggestion": ""}') == ([], False, "")
    # Tolerates code fences; no help key → false.
    assert _parse_insights('```json\n{"insights": []}\n```') == ([], False, "")
    # Non-JSON → empty.
    assert _parse_insights("nothing here") == ([], False, "")


def test_live_analysis_prompt_requests_scannable_suggestions() -> None:
    from precursor.backend.services.meeting_analysis import _SYSTEM_PROMPT

    assert "start with one direct recommendation or answer" in _SYSTEM_PROMPT
    assert "up to 3 short Markdown bullets" in _SYSTEM_PROMPT
    assert "avoid numbered run-on paragraphs" in _SYSTEM_PROMPT


def test_mark_speaker_me_roundtrip() -> None:
    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Me"}).json()["id"]
        assert client.get(f"/api/live/{sid}").json()["me_labels"] == []
        r = client.post(f"/api/live/{sid}/speakers/me", json={"label": "1:Guest-1"})
        assert r.status_code == 200
        assert r.json()["me_labels"] == ["1:Guest-1"]
        # Idempotent, and several labels may be the user (one per run).
        client.post(f"/api/live/{sid}/speakers/me", json={"label": "1:Guest-1"})
        r = client.post(f"/api/live/{sid}/speakers/me", json={"label": "2:Guest-1"})
        assert r.json()["me_labels"] == ["1:Guest-1", "2:Guest-1"]
        r = client.post(f"/api/live/{sid}/speakers/me", json={"label": "1:Guest-1", "me": False})
        assert r.json()["me_labels"] == ["2:Guest-1"]


class _SuggestProvider:
    name = "fake"

    def __init__(self, chunks: list[str]) -> None:
        self.chunks = chunks

    async def stream_chat_with_tools(self, **_kwargs):  # type: ignore[no-untyped-def]
        from precursor.backend.services.llm.base import TextDeltaEvent, UsageEvent

        for chunk in self.chunks:
            yield TextDeltaEvent(content=chunk)
        yield UsageEvent(prompt_tokens=3, completion_tokens=2, total_tokens=5)


def _suggest(client: TestClient, sid: int, question: str = "What is our SLA?") -> str:
    with client.stream(
        "POST",
        f"/api/live/{sid}/suggest",
        json={"question": question, "speaker_label": "1:Guest-2"},
    ) as resp:
        assert resp.status_code == 200
        return "".join(resp.iter_text())


def test_suggest_requires_answers_feature() -> None:
    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Off"}).json()["id"]
        r = client.post(f"/api/live/{sid}/suggest", json={"question": "Why?"})
        assert r.status_code == 409


def test_suggest_streams_and_persists_unattended_turn(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from precursor.backend.services import live_suggest

    async def _prov(_session, **_kwargs):  # type: ignore[no-untyped-def]
        return _SuggestProvider(["Our SLA is ", "99.9 percent."])

    monkeypatch.setattr(live_suggest, "get_llm_provider", _prov)

    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "Sug"}).json()["id"]
        client.patch(f"/api/live/{sid}", json={"features": ["answers"]})
        client.post(f"/api/live/{sid}/segments", json={"text": "What is our SLA?"})
        body = _suggest(client, sid)
        assert "event: token" in body
        assert "event: done" in body
        assert "event: none" not in body

        chat_id = client.get(f"/api/live/{sid}").json()["chat_id"]
        assert chat_id is not None
        msgs = client.get(f"/api/chats/{chat_id}/messages").json()
        assert [(m["role"], m["kind"]) for m in msgs] == [
            ("user", "live_question"),
            ("assistant", "live_suggestion"),
        ]
        assert msgs[0]["content"] == "[Guest-2] What is our SLA?"
        assert msgs[1]["content"] == "Our SLA is 99.9 percent."


@pytest.mark.parametrize("chunks", [["[[NONE]]"], ["[[NO", "NE]]"], ["  [[NONE]]"]])
def test_suggest_none_marker_suppresses_turn(monkeypatch, chunks) -> None:  # type: ignore[no-untyped-def]
    from precursor.backend.services import live_suggest

    async def _prov(_session, **_kwargs):  # type: ignore[no-untyped-def]
        return _SuggestProvider(chunks)

    monkeypatch.setattr(live_suggest, "get_llm_provider", _prov)

    app = create_app()
    with TestClient(app) as client:
        sid = client.post("/api/live", json={"title": "None"}).json()["id"]
        client.patch(f"/api/live/{sid}", json={"features": ["answers"]})
        body = _suggest(client, sid, "Is it Friday yet?")
        assert "event: none" in body
        assert "event: token" not in body
        assert "event: done" not in body

        chat_id = client.get(f"/api/live/{sid}").json()["chat_id"]
        assert client.get(f"/api/chats/{chat_id}/messages").json() == []


def _make_role(client: TestClient, name: str, prompt: str) -> str:
    r = client.post("/api/roles", json={"name": name, "system_prompt": prompt})
    assert r.status_code == 201, r.text
    return r.json()["name"]


def test_live_session_inherits_role_from_topic() -> None:
    app = create_app()
    with TestClient(app) as client:
        reviewer = _make_role(client, "live-inherit-reviewer", "Be strict.")
        other = _make_role(client, "live-inherit-other", "Be kind.")
        tid = client.post("/api/topics", json={"title": "Roled", "role": reviewer}).json()["id"]
        plain = client.post("/api/topics", json={"title": "Plain"}).json()["id"]

        # Created with a topic: starts with the topic's role.
        sid = client.post("/api/live", json={"topic_id": tid}).json()["id"]
        assert client.get(f"/api/live/{sid}").json()["role"] == reviewer

        # Attaching another topic overwrites it (null topic role = default).
        patched = client.patch(f"/api/live/{sid}", json={"topic_id": plain})
        assert patched.json()["role"] is None

        # An explicit role in the same request wins over the topic's.
        patched = client.patch(f"/api/live/{sid}", json={"topic_id": tid, "role": other})
        assert patched.json()["role"] == other

        # Re-sending the same topic is not an attach: the manual role stays.
        patched = client.patch(f"/api/live/{sid}", json={"topic_id": tid})
        assert patched.json()["role"] == other

        # Detaching leaves the role alone.
        patched = client.patch(f"/api/live/{sid}", json={"topic_id": None})
        assert patched.json()["role"] == other

        # Attaching from scratch takes the topic's role again.
        patched = client.patch(f"/api/live/{sid}", json={"topic_id": tid})
        assert patched.json()["role"] == reviewer


def test_live_chat_follows_session_role() -> None:
    app = create_app()
    with TestClient(app) as client:
        role = _make_role(client, "live-chat-role", "Be terse.")
        sid = client.post("/api/live", json={"title": "Chat role"}).json()["id"]
        client.patch(f"/api/live/{sid}", json={"role": role})
        chat_id = client.post(f"/api/live/{sid}/chat").json()["id"]
        assert client.get(f"/api/chats/{chat_id}").json()["role"] == role

        other = _make_role(client, "live-chat-role-2", "Be verbose.")
        client.patch(f"/api/live/{sid}", json={"role": other})
        assert client.get(f"/api/chats/{chat_id}").json()["role"] == other


def test_live_recap_and_topic_brief_use_session_role(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from precursor.backend.services.llm.base import TextDeltaEvent, UsageEvent

    systems: list[str] = []

    class _Provider:
        name = "fake"

        async def stream_chat_with_tools(self, **kwargs):  # type: ignore[no-untyped-def]
            systems.append(kwargs["messages"][0].content)
            yield TextDeltaEvent(content="ok")
            yield UsageEvent(prompt_tokens=1, completion_tokens=1, total_tokens=2)

    async def _prov(_session, **_kwargs):  # type: ignore[no-untyped-def]
        return _Provider()

    monkeypatch.setattr(one_shot, "get_llm_provider", _prov)

    app = create_app()
    with TestClient(app) as client:
        role = _make_role(client, "live-recap-role", "Answer like a pirate.")
        tid = client.post("/api/topics", json={"title": "Brief", "role": role}).json()["id"]
        client.post(f"/api/topics/{tid}/messages", json={"content": "hello"})
        sid = client.post("/api/live", json={"topic_id": tid}).json()["id"]
        client.post(f"/api/live/{sid}/segments", json={"text": "We shipped"})

        assert client.post(f"/api/live/{sid}/summary").status_code == 200
        assert client.post(f"/api/live/{sid}/topic-summary").status_code == 200

    assert systems
    assert all("Answer like a pirate." in s for s in systems)

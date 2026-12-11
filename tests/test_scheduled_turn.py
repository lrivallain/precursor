"""A scheduled topic run waits for its topic, then holds it for the whole run (#587)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from fastapi.testclient import TestClient

from precursor.backend.main import create_app
from precursor.backend.services import scheduled_turn, turn_lifecycle
from precursor.backend.services.scheduled_turn import TopicBusy, run_when_free
from tests.test_turn_starters import KIND, _gated_turns, _held_elsewhere, _topic


async def test_a_run_waits_for_a_held_topic_then_runs(monkeypatch: pytest.MonkeyPatch) -> None:
    topic_id = await _topic()
    ran, release = _gated_turns(monkeypatch)
    async with _held_elsewhere(topic_id):
        run = asyncio.create_task(run_when_free(topic_id, "Summarise", timeout=30))
        await asyncio.sleep(0.1)
        assert ran == []
    while not ran:  # the reservation ends without an event: the wait checks every 2s
        await asyncio.sleep(0.05)
    assert ran == [topic_id]
    release.set()
    await asyncio.wait_for(run, 5)


async def test_a_topic_busy_for_the_whole_timeout_skips_the_run(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topic_id = await _topic()
    ran, _release = _gated_turns(monkeypatch)
    async with _held_elsewhere(topic_id):
        with pytest.raises(TopicBusy, match="Skipped"):
            await run_when_free(topic_id, "Summarise", timeout=0.2)
    assert ran == []


async def test_a_run_whose_wait_is_over_is_skipped_on_a_free_topic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topic_id = await _topic()
    ran, _release = _gated_turns(monkeypatch)
    with pytest.raises(TopicBusy, match="Skipped"):
        await run_when_free(topic_id, "Summarise", timeout=30, wait=0)
    assert ran == []


async def test_a_run_out_of_time_once_started_is_a_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topic_id = await _topic()
    ran, _release = _gated_turns(monkeypatch)
    with pytest.raises(TimeoutError):
        await run_when_free(topic_id, "Summarise", timeout=0.2)
    assert ran == [topic_id]
    assert not turn_lifecycle.is_busy(KIND, topic_id)


async def test_the_run_holds_its_topic_before_its_turn_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topic_id = await _topic()
    entered, release = asyncio.Event(), asyncio.Event()

    async def command(*_a: Any, **_kw: Any) -> None:  # a guard or built-in command
        entered.set()
        await release.wait()

    monkeypatch.setattr(scheduled_turn, "run_scheduled_prompt", command)
    run = asyncio.create_task(run_when_free(topic_id, "/pin", timeout=30))
    await asyncio.wait_for(entered.wait(), 5)
    with pytest.raises(turn_lifecycle.TurnBusy), turn_lifecycle.reserved(KIND, topic_id):
        pass
    release.set()
    await asyncio.wait_for(run, 5)
    assert not turn_lifecycle.is_busy(KIND, topic_id)


async def test_stop_stops_the_scheduled_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    topic_id = await _topic()
    ran, _release = _gated_turns(monkeypatch)
    run = asyncio.create_task(run_when_free(topic_id, "Summarise", timeout=30))
    while not ran:
        await asyncio.sleep(0)
    assert await turn_lifecycle.cancel_running_turns(KIND, topic_id)
    with pytest.raises(turn_lifecycle.TurnStopped):
        await asyncio.wait_for(run, 5)


@pytest.mark.parametrize(
    ("raised", "status", "note"),
    [
        (TopicBusy("Skipped: busy."), "skipped", "Skipped: busy."),
        (turn_lifecycle.TurnStopped("stopped"), "ok", "Stopped by the user."),
        (TimeoutError(), "error", "Run timed out."),
    ],
)
def test_the_schedule_records_how_the_run_ended(
    monkeypatch: pytest.MonkeyPatch, raised: Exception, status: str, note: str
) -> None:
    from precursor.backend.services import scheduler as scheduler_mod

    async def fake_run(*_a: Any, **_kw: Any) -> None:
        raise raised

    monkeypatch.setattr(scheduler_mod, "run_when_free", fake_run)
    with TestClient(create_app()) as client:
        topic_id = client.post("/api/topics", json={"title": "Scheduled"}).json()["id"]
        created = client.post(
            f"/api/topics/{topic_id}/schedule",
            json={"prompt": "Summarise my inbox", "interval_seconds": 300},
        )
        assert created.status_code in (200, 201), created.text
        asyncio.run(scheduler_mod.Scheduler()._run_one(topic_id))
        schedule = client.get(f"/api/topics/{topic_id}/schedule").json()
    assert (schedule["status"], schedule["last_error"]) == (status, note)
    assert schedule["next_run_at"] is not None


async def test_an_open_approval_does_not_hold_the_run_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from precursor.backend.db import SessionLocal
    from precursor.backend.models.tool_approval import APPROVAL_PENDING, ToolApproval

    topic_id = await _topic()
    async with SessionLocal() as session:  # a card nobody answered: its turn settles it
        session.add(
            ToolApproval(
                topic_id=topic_id,
                tool_call_id="c1",
                tool_name="acme__publish",
                status=APPROVAL_PENDING,
            )
        )
        await session.commit()
    ran, release = _gated_turns(monkeypatch)
    release.set()
    await run_when_free(topic_id, "Summarise", timeout=5)
    assert ran == [topic_id]

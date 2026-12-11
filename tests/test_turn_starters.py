"""Every headless turn starter reserves its conversation (#587).

``run_topic_turn`` / ``run_chat_turn`` run their turn as the conversation's
tracked turn (``turn_lifecycle.run_tracked``): never alongside another one, and
the user's Stop stops it. Each starter applies its own policy when it is busy.
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

import anyio
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import select

from precursor.backend.db import SessionLocal, init_db
from precursor.backend.main import create_app
from precursor.backend.models import Topic
from precursor.backend.models.tool_approval import APPROVAL_PENDING, ToolApproval
from precursor.backend.routers.deps import turn_refusals
from precursor.backend.services import approval_expiry_ticker, step_plan_runner, turn_lifecycle
from precursor.backend.services.turn import run_topic_turn
from precursor.backend.services.unattended_approvals import expire_overdue, resume_headless
from tests.test_step_plans import _by_title, _fake_llm, _started

KIND = "topic"


async def _topic() -> int:
    await init_db()
    async with SessionLocal() as session:
        topic = Topic(title="Starter", slug=f"starter-{uuid4().hex[:8]}")
        session.add(topic)
        await session.commit()
        return topic.id


def _gated_turns(monkeypatch: pytest.MonkeyPatch) -> tuple[list[int], asyncio.Event]:
    """Fake turns that run until the returned event is set: the topics they ran in."""
    ran: list[int] = []
    release = asyncio.Event()

    async def turn(_kind: str, container_id: int, *_a: Any, **_kw: Any) -> None:
        ran.append(container_id)
        await release.wait()

    monkeypatch.setattr("precursor.backend.services.turn.run_container_turn", turn)
    return ran, release


@contextlib.asynccontextmanager
async def _held_elsewhere(topic_id: int) -> AsyncIterator[None]:
    """The topic reserved by another starter (another task, not this context)."""
    held, release = asyncio.Event(), asyncio.Event()

    async def hold() -> None:
        with turn_lifecycle.reserved(KIND, topic_id):
            held.set()
            await release.wait()

    holder = asyncio.create_task(hold())
    await held.wait()
    try:
        yield
    finally:
        release.set()
        await holder


async def test_a_turn_never_starts_while_another_starter_holds_the_topic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topic_id = await _topic()
    ran, _release = _gated_turns(monkeypatch)
    async with _held_elsewhere(topic_id):
        with pytest.raises(turn_lifecycle.TurnBusy) as busy:
            await run_topic_turn(topic_id, "hello")
    assert ran == [] and (busy.value.kind, busy.value.container_id) == (KIND, topic_id)


async def test_a_turn_takes_over_its_callers_own_reservation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topic_id = await _topic()
    ran, release = _gated_turns(monkeypatch)
    release.set()
    with turn_lifecycle.reserved(KIND, topic_id) as reservation:
        await run_topic_turn(topic_id, "hello")
        assert reservation.bound
    assert ran == [topic_id] and not turn_lifecycle.is_busy(KIND, topic_id)


async def test_stop_stops_the_turn_and_not_its_caller(monkeypatch: pytest.MonkeyPatch) -> None:
    topic_id = await _topic()
    ran, _release = _gated_turns(monkeypatch)
    caller = asyncio.create_task(run_topic_turn(topic_id, "hello"))
    while not ran:
        await asyncio.sleep(0)
    assert ran == [topic_id] and turn_lifecycle.is_busy(KIND, topic_id)
    assert await turn_lifecycle.cancel_running_turns(KIND, topic_id)
    with pytest.raises(turn_lifecycle.TurnStopped):
        await caller
    assert not caller.cancelled()
    await asyncio.sleep(0)
    assert not turn_lifecycle.is_busy(KIND, topic_id)


async def test_a_timed_out_caller_cancels_its_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    topic_id = await _topic()
    _gated_turns(monkeypatch)
    with pytest.raises(TimeoutError), anyio.fail_after(0.05):
        await run_topic_turn(topic_id, "hello")
    await asyncio.sleep(0)
    assert not turn_lifecycle.is_busy(KIND, topic_id)


async def test_the_turns_own_error_reaches_its_caller(monkeypatch: pytest.MonkeyPatch) -> None:
    topic_id = await _topic()

    async def failing(*_a: Any, **_kw: Any) -> None:
        raise RuntimeError("provider down")

    monkeypatch.setattr("precursor.backend.services.turn.run_container_turn", failing)
    with pytest.raises(RuntimeError, match="provider down"):
        await run_topic_turn(topic_id, "hello")
    await asyncio.sleep(0)
    assert not turn_lifecycle.is_busy(KIND, topic_id)


def test_a_route_answers_409_for_a_busy_or_stopped_turn() -> None:
    for error in (turn_lifecycle.TurnBusy(KIND, 1), turn_lifecycle.TurnStopped("stopped")):
        with pytest.raises(HTTPException) as refused, turn_refusals():
            raise error
        assert refused.value.status_code == 409


async def test_a_hand_back_waits_for_a_held_source_then_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topic_id = await _topic()
    ran: list[int] = []

    async def turn(source_id: int, _prompt: str, **_kw: Any) -> None:
        ran.append(source_id)

    monkeypatch.setattr("precursor.backend.services.turn.run_topic_turn", turn)
    async with _held_elsewhere(topic_id):
        step_plan_runner.hand_back(topic_id, "Plan", reviewed_by_user=False)
        await asyncio.sleep(0.05)
        assert ran == []
    await asyncio.wait_for(asyncio.gather(*step_plan_runner._HAND_BACKS), 5)
    assert ran == [topic_id]


async def test_a_hand_back_that_loses_the_race_waits_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    topic_id = await _topic()
    calls: list[int] = []

    async def turn(source_id: int, _prompt: str, **_kw: Any) -> None:
        calls.append(source_id)
        if len(calls) == 1:
            raise turn_lifecycle.TurnBusy("topic", source_id)

    monkeypatch.setattr("precursor.backend.services.turn.run_topic_turn", turn)
    step_plan_runner.hand_back(topic_id, "Plan", reviewed_by_user=False)
    await asyncio.wait_for(asyncio.gather(*step_plan_runner._HAND_BACKS), 5)
    assert calls == [topic_id, topic_id]


async def test_a_step_turn_busy_waits_without_spending_an_attempt(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    waited: list[tuple[str, int]] = []
    notes: list[str] = []
    calls = 0

    async def call(_session: Any) -> str:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise turn_lifecycle.TurnBusy("chat", 7)
        return "drafted"

    async def wait(kind: str, container_id: int, *, approvals_wait: bool = True) -> None:
        assert approvals_wait is False  # the turn takes over open approvals
        waited.append((kind, container_id))

    async def note(_plan_id: int, text: str) -> None:
        notes.append(text)

    monkeypatch.setattr(step_plan_runner, "wait_until_free", wait)
    monkeypatch.setattr(step_plan_runner, "_note", note)

    class Session:
        async def rollback(self) -> None:
            raise AssertionError("not a failed call")

    assert await step_plan_runner._retried(1, call, Session()) == "drafted"  # type: ignore[arg-type]
    assert waited == [("chat", 7)] and notes == []


async def test_a_stopped_step_turn_is_not_retried() -> None:
    calls = 0

    async def call(_session: Any) -> None:
        nonlocal calls
        calls += 1
        raise turn_lifecycle.TurnStopped("stopped")

    with pytest.raises(turn_lifecycle.TurnStopped):
        await step_plan_runner._retried(1, call, object())  # type: ignore[arg-type]
    assert calls == 1


async def test_an_unattended_resume_on_a_held_topic_is_put_off() -> None:
    topic_id = await _topic()
    async with _held_elsewhere(topic_id):
        assert await resume_headless(topic_id) is False


async def test_an_overdue_approval_waits_while_its_topic_is_held() -> None:
    topic_id = await _topic()
    async with SessionLocal() as session:
        session.add(
            ToolApproval(
                topic_id=topic_id,
                tool_call_id="c1",
                tool_name="acme__publish",
                expires_at=datetime.now(UTC) - timedelta(minutes=1),
            )
        )
        await session.commit()
    async with _held_elsewhere(topic_id):
        assert topic_id not in await expire_overdue()
    async with SessionLocal() as session:
        row = (
            await session.execute(select(ToolApproval).where(ToolApproval.topic_id == topic_id))
        ).scalar_one()
    assert row.status == APPROVAL_PENDING
    assert topic_id in await expire_overdue()


async def test_the_expiry_ticker_tries_a_put_off_resume_again(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    expired = [[42], []]
    answers = [False, True]
    resumed: list[int] = []

    async def overdue() -> list[int]:
        return expired.pop(0)

    async def resume(topic_id: int) -> bool:
        resumed.append(topic_id)
        return answers.pop(0)

    monkeypatch.setattr(approval_expiry_ticker, "expire_overdue", overdue)
    monkeypatch.setattr(approval_expiry_ticker, "resume_headless", resume)
    ticker = approval_expiry_ticker.ApprovalExpiryTicker()
    ticker._started_at = 0.0
    for _ in range(2):
        await ticker.run_once()
        await asyncio.gather(*ticker._resumes)
    assert resumed == [42, 42] and not ticker._owed


@pytest.mark.parametrize(
    ("error", "detail"),
    [("busy", "already running"), ("stopped", "was stopped")],
)
def test_a_draft_on_a_busy_or_stopped_step_answers_409(
    monkeypatch: pytest.MonkeyPatch, error: str, detail: str
) -> None:
    from precursor.backend.services import step_plan_llm

    _fake_llm(monkeypatch)

    async def _refused(chat_id: int, *_a: Any, **_kw: Any) -> Any:
        if error == "busy":
            raise turn_lifecycle.TurnBusy("chat", chat_id)
        raise turn_lifecycle.TurnStopped("stopped")

    with TestClient(create_app()) as client:
        sid = _by_title(_started(client))["Quote"]["id"]
        monkeypatch.setattr(step_plan_llm, "run_chat_turn", _refused)
        res = client.post(f"/api/steps/{sid}/artifact/generate", json={})
        assert res.status_code == 409, res.text
        assert detail in res.json()["detail"]


async def test_stopping_a_review_turn_pauses_the_run(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    async def plan(_session: Any, _plan_id: int) -> Any:
        return SimpleNamespace(source_topic_id=1, source_chat_id=None)

    async def stopped(*_a: Any, **_kw: Any) -> None:
        raise turn_lifecycle.TurnStopped("stopped")

    monkeypatch.setattr(step_plan_runner.svc, "get_plan", plan)
    monkeypatch.setattr(step_plan_runner._Review, "review_steps", stopped)
    with pytest.raises(turn_lifecycle.TurnStopped):
        await step_plan_runner._review(1, "balanced")

"""A chat or topic parent's hand-back survives a restart (#579).

The notice is stored in the parent's transcript, with a pending turn
(``durable_turns``), in the commit that marks the reports delivered; the parent's
turn runs from it and clears the pending turn. One left by a stop is recovered
once: the turn runs again from the stored notice if nothing answered it,
otherwise it is dropped.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from sqlalchemy import delete, select

from precursor.backend.db import SessionLocal
from precursor.backend.models import Message, MessageRole, PendingTurn
from precursor.backend.services.sub_session_ticker import SubSessionTicker
from precursor.backend.services.sub_sessions import handback, runner
from precursor.backend.services.sub_sessions.common import MESSAGE_KIND_SUB_SESSION
from precursor.backend.services.turn import TurnResult
from tests.sub_session_helpers import (  # noqa: F401 (fixtures)
    _clean,
    _drain,
    _parent_chat,
    _parents_are_mid_turn,
    _report_pending_on_busy_parent,
    _row,
)

Run = tuple[int, int | None]


@pytest.fixture(name="runs")
def runs_fixture(monkeypatch: pytest.MonkeyPatch) -> list[Run]:
    """Fake headless turns; the hand-back ones are recorded with their stored notice."""
    seen: list[Run] = []

    async def fake_turn(_kind: str, chat_id: int, prompt: str, **kw: Any) -> TurnResult:
        message_id = kw.get("user_message_id")
        if kw.get("message_kind") == MESSAGE_KIND_SUB_SESSION:
            seen.append((chat_id, message_id))
        async with SessionLocal() as session:
            if message_id is None:
                session.add(Message(chat_id=chat_id, role=MessageRole.USER, content=prompt))
            session.add(Message(chat_id=chat_id, role=MessageRole.ASSISTANT, content="noted"))
            await session.commit()
        return TurnResult()

    monkeypatch.setattr("precursor.backend.services.turn.run_container_turn", fake_turn)
    return seen


async def _notices(chat_id: int) -> list[Message]:
    async with SessionLocal() as session:
        found = await session.execute(
            select(Message)
            .where(Message.chat_id == chat_id, Message.kind == MESSAGE_KIND_SUB_SESSION)
            .order_by(Message.id)
        )
        return list(found.scalars())


async def _crashed_delivery(
    monkeypatch: pytest.MonkeyPatch, link_to: str | None = None
) -> tuple[int, str, str]:
    """A report delivered, its notice stored, and the app stopped before the turn.

    ``link_to`` makes the parent itself a finished child of that conversation.
    """
    parent, child = await _report_pending_on_busy_parent(monkeypatch)
    if link_to is not None:
        from tests.sub_session_helpers import _link

        async with SessionLocal() as session:
            session.add(_link(parent, link_to, state="done", outcome="idle", notify_parent=True))
            await session.commit()
    monkeypatch.setattr("precursor.backend.services.events._live_streams", {})
    with monkeypatch.context() as patch:
        patch.setattr(runner, "start_turn", lambda *_a, **_kw: True)
        assert await handback.deliver(parent)
    return await _chat_id(parent), parent, child


async def _owed(chat_id: int) -> list[int]:
    """The stored messages of the chat's pending turns."""
    async with SessionLocal() as session:
        found = await session.execute(
            select(PendingTurn.user_message_id).where(
                PendingTurn.kind == "chat", PendingTurn.container_id == chat_id
            )
        )
        return list(found.scalars())


async def _chat_id(public_id: str) -> int:
    from precursor.backend.models import Chat

    async with SessionLocal() as session:
        found = await session.execute(select(Chat.id).where(Chat.public_id == public_id))
        return int(found.scalar_one())


async def test_the_notice_is_stored_with_the_acknowledgement(
    runs: list[Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    chat_id, _parent, child = await _crashed_delivery(monkeypatch)
    notices = await _notices(chat_id)
    assert len(notices) == 1 and notices[0].role == MessageRole.USER
    assert "Sub-session report" in notices[0].content
    assert (await _row(child)).handback_status == "delivered"
    assert await _owed(chat_id) == [notices[0].id]
    assert runs == []


async def test_a_delivery_cut_short_runs_again_from_its_stored_notice(
    runs: list[Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    chat_id, _parent, _child = await _crashed_delivery(monkeypatch)
    await SubSessionTicker().run_once()
    await _drain()
    (notice,) = await _notices(chat_id)
    assert runs == [(chat_id, notice.id)]
    assert await _owed(chat_id) == []
    # Recovered once: a further tick starts nothing.
    await SubSessionTicker().run_once()
    await _drain()
    assert len(runs) == 1


async def test_a_notice_already_answered_is_only_settled(
    runs: list[Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    chat_id, parent, child = await _crashed_delivery(monkeypatch)
    async with SessionLocal() as session:
        session.add(Message(chat_id=chat_id, role=MessageRole.ASSISTANT, content="seen"))
        await session.commit()
    assert not await handback.deliver(parent)
    assert runs == []
    assert (await _row(child)).handback_status == "delivered"


async def test_a_cleared_history_settles_the_delivery(
    runs: list[Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    chat_id, parent, child = await _crashed_delivery(monkeypatch)
    async with SessionLocal() as session:
        await session.execute(delete(Message).where(Message.chat_id == chat_id))
        await session.commit()
    assert not await handback.deliver(parent)
    assert runs == []
    assert (await _row(child)).handback_status == "delivered"


async def test_new_reports_wait_for_the_notice_in_flight(
    runs: list[Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    chat_id, parent, first = await _crashed_delivery(monkeypatch)
    later = await _report_on(parent, monkeypatch)
    assert await handback.deliver(parent)
    await _drain()
    notice = (await _notices(chat_id))[0]
    assert runs == [(chat_id, notice.id)]
    assert (await _row(first)).handback_status == "delivered"
    assert (await _row(later)).handback_status == "pending"
    # Its own notice comes next, as a turn of its own.
    assert await handback.deliver(parent)
    await _drain()
    assert len(await _notices(chat_id)) == 2
    assert (await _row(later)).handback_status == "delivered"


async def _report_on(parent: str, monkeypatch: pytest.MonkeyPatch) -> str:
    """Another child of ``parent`` that finished and waits to report."""
    from tests.sub_session_helpers import _spawn

    chat_id = await _chat_id(parent)
    monkeypatch.setattr("precursor.backend.services.events._live_streams", {("chat", chat_id): 1})
    child = await _spawn(parent, "later")
    await _drain()
    monkeypatch.setattr("precursor.backend.services.events._live_streams", {})
    assert (await _row(child)).handback_status == "pending"
    return child


async def _in_its_report_turn(
    monkeypatch: pytest.MonkeyPatch, patch: pytest.MonkeyPatch
) -> tuple[str, str]:
    """A parent running its (endless) turn on a child's report: ``(parent, child)``."""
    parent, child = await _report_pending_on_busy_parent(monkeypatch)
    monkeypatch.setattr("precursor.backend.services.events._live_streams", {})
    started = asyncio.Event()

    async def endless(*_a: Any, **_kw: Any) -> TurnResult:
        started.set()
        await asyncio.sleep(60)
        return TurnResult()

    patch.setattr("precursor.backend.services.turn.run_container_turn", endless)
    assert await handback.deliver(parent)
    await asyncio.wait_for(started.wait(), 5)
    return parent, child


async def test_stopping_the_parents_turn_settles_its_reports(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _parent, child = await _in_its_report_turn(monkeypatch, monkeypatch)
    for task in list(runner._TASKS):
        task.cancel()
    await _drain()
    assert (await _row(child)).handback_status == "delivered"


async def test_a_shutdown_leaves_the_delivery_to_recover(
    runs: list[Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        parent, child = await _in_its_report_turn(monkeypatch, patch)
        await runner.shutdown()
    chat_id = await _chat_id(parent)
    assert len(await _owed(chat_id)) == 1
    runner.resume()
    await SubSessionTicker().run_once()
    await _drain()
    (notice,) = await _notices(chat_id)
    assert runs == [(chat_id, notice.id)]
    assert await _owed(chat_id) == []
    assert (await _row(child)).handback_status == "delivered"


async def test_a_headless_turn_runs_from_a_stored_user_message(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from precursor.backend.services import turn
    from tests.test_turn_engine_branches import _Manager

    chat_id, _parent = await _parent_chat()
    _other_id, _other = await _parent_chat("Other")
    async with SessionLocal() as session:
        stored = Message(chat_id=chat_id, role=MessageRole.USER, content="stored notice")
        foreign = Message(chat_id=_other_id, role=MessageRole.USER, content="elsewhere")
        session.add_all([stored, foreign])
        await session.commit()
        stored_id, foreign_id = stored.id, foreign.id
    histories: list[list[Any]] = []

    async def loop(**kwargs: Any) -> Any:
        histories.append(kwargs["history"])
        return
        yield

    monkeypatch.setattr(turn, "get_mcp_client_manager", _Manager)
    monkeypatch.setattr(turn, "run_tool_loop", loop)
    result = await turn.run_container_turn("chat", chat_id, "ignored", user_message_id=stored_id)
    assert result.user_message_id == stored_id
    assert "stored notice" in str(histories[-1][-1])
    async with SessionLocal() as session:
        found = await session.execute(
            select(Message.id).where(Message.chat_id == chat_id, Message.role == MessageRole.USER)
        )
        assert list(found.scalars()) == [stored_id]
    # Another conversation's message is never answered here.
    refused = await turn.run_container_turn("chat", chat_id, "x", user_message_id=foreign_id)
    assert refused.user_message_id is None
    assert len(histories) == 1


async def test_a_recovered_parent_reports_to_its_own_parent_once_after_its_turn(
    runs: list[Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime, timedelta

    from precursor.backend.models import SubSession

    _grand_id, grand = await _parent_chat("Grandparent")
    chat_id, parent, child = await _crashed_delivery(monkeypatch, link_to=grand)
    async with SessionLocal() as session:
        link = (
            await session.execute(select(SubSession).where(SubSession.child_public_id == parent))
        ).scalar_one()
        assert link.state == "started"
        link.updated_at = datetime.now(UTC) - timedelta(minutes=5)
        await session.commit()
    await SubSessionTicker().run_once()
    await _drain()
    notice = (await _notices(chat_id))[0]
    assert runs[0] == (chat_id, notice.id)
    # The grandparent heard of the parent once, after its recovered turn.
    assert (await _row(parent)).outcome == "idle"
    assert (await _row(child)).handback_status == "delivered"


async def test_a_recovered_parent_that_had_answered_rests_once(
    runs: list[Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    from precursor.backend.models import SubSession

    grand_id, grand = await _parent_chat("Grandparent")
    chat_id, parent, child = await _crashed_delivery(monkeypatch, link_to=grand)
    async with SessionLocal() as session:
        session.add(Message(chat_id=chat_id, role=MessageRole.ASSISTANT, content="seen"))
        await session.commit()
    assert not await handback.deliver(parent)
    await _drain()
    # The parent isn't run again; only the grandparent takes its report.
    assert [chat for chat, _ in runs] == [grand_id]
    assert (await _row(child)).handback_status == "delivered"
    async with SessionLocal() as session:
        link = (
            await session.execute(select(SubSession).where(SubSession.child_public_id == parent))
        ).scalar_one()
    # Its turn ended before the stop: the grandparent hears "idle", not "failed".
    assert (link.state, link.outcome) == ("done", "idle")


async def test_stopping_a_parent_whose_delivery_was_cut_short_never_reruns_it(
    runs: list[Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    _chat, parent, child = await _crashed_delivery(monkeypatch)
    from precursor.backend.services.sub_sessions.common import load

    async with SessionLocal() as session:
        conv = await load(session, parent)
    assert conv is not None
    await runner.stop(conv)
    await SubSessionTicker().run_once()
    await _drain()
    assert runs == []
    assert (await _row(child)).handback_status == "delivered"


async def test_a_recovered_tool_call_without_its_answer_is_not_a_rest(
    runs: list[Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    _grand_id, grand = await _parent_chat("Grandparent")
    chat_id, parent, child = await _crashed_delivery(monkeypatch, link_to=grand)
    async with SessionLocal() as session:
        session.add(
            Message(chat_id=chat_id, role=MessageRole.ASSISTANT, content="", tool_calls="[]")
        )
        await session.commit()
    assert not await handback.deliver(parent)
    await _drain()
    assert runs == []
    assert (await _row(child)).handback_status == "delivered"
    # Cut short mid-turn: left to the orphan sweep, not reported as idle.
    assert (await _row(parent)).state == "started"


async def test_a_child_sent_again_during_the_report_turn_leaves_it_owed(
    runs: list[Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    from precursor.backend.services.sub_sessions import spawn as svc

    chat_id, _parent, child = await _crashed_delivery(monkeypatch)
    (notice,) = await _notices(chat_id)
    # The parent sends its child a follow-up, which rests again: its report
    # no longer erases the delivery the app stopped in.
    async with SessionLocal() as session:
        await svc.send(session, child, "and also")
    await _drain()
    assert (chat_id, notice.id) in runs
    assert await _owed(chat_id) == []


async def test_stopping_runs_down_only_the_delivery_it_cut_short(
    runs: list[Run], monkeypatch: pytest.MonkeyPatch
) -> None:
    from precursor.backend.services import durable_turns, turn_lifecycle
    from precursor.backend.services.sub_sessions.common import load

    _grand_id, grand = await _parent_chat("Grandparent")
    chat_id, parent, _child = await _crashed_delivery(monkeypatch, link_to=grand)
    newer: list[int] = []

    async def cancel(_kind: str, _cid: int) -> bool:
        # The cut-short turn settles as it unwinds, and a newer delivery is
        # staged, which SQLite may hand the freed row id.
        (owed,) = await _owed(chat_id)
        await durable_turns.clear("chat", chat_id, owed)
        async with SessionLocal() as session:
            row = await durable_turns.stage(
                session, "chat", chat_id, "newer", message_kind="sub_session", source="sub_session"
            )
            await session.commit()
            newer.append(row.user_message_id)
        return False

    monkeypatch.setattr(turn_lifecycle, "cancel_running_turns", cancel)
    async with SessionLocal() as session:
        conv = await load(session, parent)
    assert conv is not None
    await runner.stop(conv)
    assert await _owed(chat_id) == newer
    # Nothing ran to record the stop: the grandparent hears "cancelled", not "failed".
    link = await _row(parent)
    assert (link.state, link.outcome) == ("done", "cancelled")

"""A headless turn resumed after an approval keeps the tools of the turn it resumes (#677)."""

from __future__ import annotations

from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import delete, update

from precursor import plugin_api
from precursor.backend.db import SessionLocal
from precursor.backend.models import Chat, PendingTurn, StepPlan, SubSession, ToolApproval, Topic
from precursor.backend.services import approvals
from precursor.backend.services.headless_tools import SESSION_TOOLS, SKILL_READ_TOOLS
from precursor.backend.services.llm.base import ProviderEvent, ToolCallsEvent, TurnDoneEvent
from precursor.backend.services.mcp.client import ActiveTools
from precursor.backend.services.sub_sessions import handback, runner
from precursor.backend.services.sub_sessions.common import MESSAGE_KIND_SUB_SESSION, load
from precursor.backend.services.turn import run_container_turn
from precursor.backend.services.unattended_approvals import expire_overdue, resume_headless
from precursor.backend.services.workspaces import HEADLESS_PRECURSOR_TOOLS
from tests.sub_session_helpers import (  # noqa: F401 (fixtures)
    Turn,
    _clean,
    _drain,
    _parent_chat,
    _parents_are_mid_turn,
    _row,
    _spawn,
    turns_fixture,
)
from tests.test_topic_turn import (
    _answer,
    _Call,
    _install_mcp,
    _install_provider,
    _ScriptedProvider,
    enabled_servers,  # noqa: F401
)
from tests.test_unattended_approvals import _WRITE, _expire_now

pytestmark = pytest.mark.usefixtures("enabled_servers")

_OWNER = "resume-test"


@pytest.fixture(autouse=True)
async def _forget_trees() -> AsyncIterator[None]:
    """Leave no started child behind: a later test's app ticker would hand it
    back to its parent, running a turn on that test's scripted provider."""
    yield
    async with SessionLocal() as session:
        await session.execute(delete(SubSession))
        await session.execute(delete(PendingTurn))
        await session.commit()


@pytest.fixture
def kept(monkeypatch: pytest.MonkeyPatch) -> list[frozenset[str]]:
    """The tools of the "precursor" server each turn (or settle step) kept, in order."""
    sets: list[frozenset[str]] = []
    original = ActiveTools.restrict_server_tools

    def record(self: ActiveTools, server: str, allowed: Any) -> None:
        if server == "precursor":
            sets.append(frozenset(allowed))
        original(self, server, allowed)

    monkeypatch.setattr(ActiveTools, "restrict_server_tools", record)
    return sets


def _gated(call_id: str) -> list[ProviderEvent]:
    """A round calling the gated ``acme__publish`` tool: the turn parks on it."""
    calls = [_Call(call_id, "acme__publish")]
    return [ToolCallsEvent(calls=calls), TurnDoneEvent(finish_reason="tool_calls")]  # type: ignore[arg-type]


async def _manual(model: type[Chat] | type[Topic], row_id: int) -> None:
    async with SessionLocal() as session:
        row = await session.get(model, row_id)
        assert row is not None
        row.approval_policy = "manual"
        await session.commit()


async def _restart(child: str) -> None:
    async with SessionLocal() as session:
        await session.execute(
            update(SubSession).where(SubSession.child_public_id == child).values(state="started")
        )
        await session.commit()


async def _open_approvals(kind: str, conv_id: int) -> list[ToolApproval]:
    async with SessionLocal() as session:
        return await approvals.list_approvals(session, kind, conv_id)  # type: ignore[arg-type]


async def _deny_all(chat_id: int) -> None:
    async with SessionLocal() as session:
        for waiting in await plugin_api.pending_approvals(session, _OWNER, chat_id):
            await plugin_api.decide_approval(session, _OWNER, chat_id, waiting.id, approve=False)


def _resumed_as(kept: list[frozenset[str]]) -> frozenset[str]:
    """The set the parked turn had, after checking the resume kept exactly it."""
    first, *resumed = kept
    assert resumed and all(tools == first for tools in resumed)
    assert first >= HEADLESS_PRECURSOR_TOOLS and "post_message" not in first
    return first


async def test_a_step_draft_resumed_by_a_plugin_keeps_its_skill_tools(
    monkeypatch: pytest.MonkeyPatch, kept: list[frozenset[str]]
) -> None:
    _script(monkeypatch, parks=1)
    async with SessionLocal() as session:
        plan = StepPlan(title="Plan", source_text="Prepare the review")
        session.add(plan)
        await session.flush()
        chat = Chat(title="Draft", slug=f"draft-{uuid4().hex}", step_plan_id=plan.id)
        chat.approval_policy = "manual"
        session.add(chat)
        await session.commit()
        chat_id = chat.id

    assert (await run_container_turn("chat", chat_id, "Draft the step")).awaiting_approval
    await _deny_all(chat_id)
    answer = await plugin_api.resume_assistant(_OWNER, chat_id)

    assert answer.reply == "Done."
    assert _resumed_as(kept) >= SKILL_READ_TOOLS


async def _child(kind: str) -> tuple[int, str, int]:
    """A parent chat, and a child of ``kind`` it spawned, started again as a send
    does (``spawn.send``) once its spawn's (fake) turn rested: parent id, child
    public id, child id."""
    parent_id, parent = await _parent_chat()
    child = await _spawn(parent, kind=kind)
    await _drain()
    async with SessionLocal() as session:
        conv = await load(session, child)
        assert conv is not None
    await _restart(child)
    await _manual(Topic if kind == "topic" else Chat, conv.id)
    return parent_id, child, conv.id


async def _runner_turn(
    monkeypatch: pytest.MonkeyPatch, kind: str, conv_id: int, child: str
) -> None:
    """The runner's turn in the child, recorded as it records one, that parks."""
    monkeypatch.setattr("precursor.backend.services.turn.run_container_turn", run_container_turn)

    async def no_handback(_rest: Any) -> None:
        return None

    monkeypatch.setattr(handback, "after_park", no_handback)
    await runner._run_and_report(kind, conv_id, child, "go", None, None)  # type: ignore[arg-type]
    assert (await _row(child)).outcome == "parked"
    assert all(row.session_tools for row in await _open_approvals(kind, conv_id))


def _script(monkeypatch: pytest.MonkeyPatch, parks: int) -> None:
    """``parks`` turns that each park on a gated call, then an answer."""
    rounds = [_gated(f"w{n}") for n in range(parks)]
    _install_provider(monkeypatch, _ScriptedProvider(*rounds, _answer("Done.")))
    _install_mcp(monkeypatch, tools=[_WRITE])


async def _expire_and_resume(topic_id: int) -> None:
    await _expire_now(topic_id)
    assert await expire_overdue() == [topic_id]
    assert await resume_headless(topic_id)


@pytest.mark.parametrize("by_runner", [True, False])
async def test_a_child_resumed_after_its_approval_expired_keeps_what_its_turn_had(
    monkeypatch: pytest.MonkeyPatch,
    kept: list[frozenset[str]],
    turns: list[Turn],
    by_runner: bool,
) -> None:
    _parent_id, child, topic_id = await _child("topic")
    _script(monkeypatch, parks=1)

    if by_runner:
        await _runner_turn(monkeypatch, "topic", topic_id, child)
    else:  # another headless turn in the same child (a scheduled one)
        assert (await run_container_turn("topic", topic_id, "go")).awaiting_approval
    await _expire_and_resume(topic_id)

    assert (_resumed_as(kept) >= SESSION_TOOLS) is by_runner


async def test_a_topic_resumed_with_two_parked_turns_keeps_the_latest_ones_tools(
    monkeypatch: pytest.MonkeyPatch, kept: list[frozenset[str]], turns: list[Turn]
) -> None:
    _parent_id, child, topic_id = await _child("topic")
    _script(monkeypatch, parks=2)
    await _runner_turn(monkeypatch, "topic", topic_id, child)
    kept.clear()

    # An unattended topic doesn't move on: a scheduled turn parks beside the runner's,
    # and the resume of both calls continues the scheduled turn.
    assert (await run_container_turn("topic", topic_id, "nightly")).awaiting_approval
    await _expire_and_resume(topic_id)

    assert SESSION_TOOLS.isdisjoint(_resumed_as(kept))


@pytest.mark.parametrize("kind", [MESSAGE_KIND_SUB_SESSION, None])
async def test_a_parent_resumed_after_a_runner_turn_keeps_the_session_tools(
    monkeypatch: pytest.MonkeyPatch, kept: list[frozenset[str]], turns: list[Turn], kind: str | None
) -> None:
    """The runner's turn in a tree's root: on its children's report, or on a
    message sent to it (``send_to_session`` works on the root too)."""
    parent_id, parent = await _parent_chat()
    await _spawn(parent)
    await _drain()
    await _manual(Chat, parent_id)
    _script(monkeypatch, parks=1)

    parked = await run_container_turn(
        "chat", parent_id, "Your child is done", message_kind=kind, sub_session=True
    )
    assert parked.awaiting_approval
    await _deny_all(parent_id)
    assert (await plugin_api.resume_assistant(_OWNER, parent_id)).reply == "Done."

    assert _resumed_as(kept) >= SESSION_TOOLS


@pytest.mark.parametrize("taken", ["child", "parent"])
async def test_a_plugin_turn_after_a_runner_turn_gets_no_session_tools(
    monkeypatch: pytest.MonkeyPatch, kept: list[frozenset[str]], turns: list[Turn], taken: str
) -> None:
    parent_id, child, child_id = await _child("chat")
    chat_id = child_id if taken == "child" else parent_id
    await _manual(Chat, chat_id)
    _script(monkeypatch, parks=2)

    # The runner's turn parks: the child's on its prompt, the parent's on a report.
    if taken == "child":
        await _runner_turn(monkeypatch, "chat", child_id, child)
    else:
        monkeypatch.setattr(
            "precursor.backend.services.turn.run_container_turn", run_container_turn
        )
        report = await run_container_turn(
            "chat", parent_id, "report", message_kind=MESSAGE_KIND_SUB_SESSION, sub_session=True
        )
        assert report.awaiting_approval
    kept.clear()
    # A plugin's turn then takes the chat (moving on from those approvals) and parks too.
    assert (await plugin_api.ask_assistant(chat_id, "Something else")).awaiting_approval
    await _deny_all(chat_id)
    assert (await plugin_api.resume_assistant(_OWNER, chat_id)).reply == "Done."

    assert SESSION_TOOLS.isdisjoint(_resumed_as(kept))

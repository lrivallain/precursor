"""Waiting for a satellite that is offline (ADR-0003, issue #703, v3b).

Conversations wait through their wakeup (``wakeups.schedule(satellite=)``),
workflow steps through ``satellite_wait``. The hub is driven by hand: a
satellite is "online" while the test says so.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from precursor.backend.db import SessionLocal, init_db
from precursor.backend.models import AgentRun, AppSetting, Topic, Wakeup
from precursor.backend.models.workflow import Workflow, WorkflowRunStep, WorkflowStep
from precursor.backend.services import wakeups
from precursor.backend.services.agents.workflow_engine import satellite_wait
from precursor.backend.services.agents.workflow_engine.steps import _launch_step
from precursor.backend.services.mcp.client import get_mcp_client_manager
from precursor.backend.services.remote_access import sessions as store
from precursor.backend.services.satellites.hub import SatelliteOffline, get_hub
from tests.test_agents import _FakeWorkflowManager, _open_run_for, _seed_linear_workflow

Online = Callable[[str], bool]


@pytest.fixture
async def mac(monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[set[str]]:
    """Satellite ``mac``, paired and registered; offline until added to the set."""
    await init_db()
    online: set[str] = set()
    monkeypatch.setattr(get_hub(), "online", lambda name: name in online)

    def pair(state: store.RemoteAccessState) -> None:
        store.replace_satellite(state, "mac")

    await store.update(pair)
    get_mcp_client_manager().register_satellite_entry("mac")
    try:
        yield online
    finally:
        get_mcp_client_manager().unregister_satellite_entry("mac")

        def unpair(state: store.RemoteAccessState) -> None:
            state.sessions = [s for s in state.sessions if not s.is_satellite]

        await store.update(unpair)
        async with SessionLocal() as session:
            for row in (await session.execute(select(Wakeup))).scalars().all():
                await session.delete(row)
            setting = await session.get(AppSetting, satellite_wait.SETTING)
            if setting is not None:
                await session.delete(setting)
            # The database is shared: no step left waiting for the next test.
            waiting = select(WorkflowRunStep).where(WorkflowRunStep.status == "waiting")
            for step in (await session.execute(waiting)).scalars().all():
                step.status = "cancelled"
            await session.commit()


async def _topic() -> int:
    async with SessionLocal() as session:
        topic = Topic(title="Waits for the laptop", slug=f"wait-{datetime.now(UTC).timestamp()}")
        session.add(topic)
        await session.commit()
        return topic.id


async def test_a_wakeup_waits_for_a_satellite_and_wakes_when_it_is_back(mac: set[str]) -> None:
    topic_id = await _topic()
    later = datetime.now(UTC) + timedelta(hours=2)
    async with SessionLocal() as session:
        with pytest.raises(wakeups.WakeupError, match="No satellite named 'laptop'"):
            await wakeups.schedule(
                session, "topic", topic_id, wake_at=later, prompt="go on", satellite="laptop"
            )
        wakeup = await wakeups.schedule(
            session, "topic", topic_id, wake_at=later, prompt="go on", satellite="mac"
        )
        assert wakeups.as_dict(wakeup)["satellite"] == "mac"
        assert await wakeups.wake_returned(session, get_hub().online) == 0  # still away
        assert await wakeups.due(session) == []
        mac.add("mac")
        assert await wakeups.wake_returned(session, get_hub().online) == 1
        [due] = await wakeups.due(session)
        assert "satellite 'mac' is back" in wakeups.wake_message(due, True)
        assert "still offline" in wakeups.wake_message(due, False)
        listed = await wakeups.list_pending(session)
        assert [w.satellite for w in listed] == ["mac"]


def test_the_offline_answer_says_how_to_wait() -> None:
    assert "satellite='mac'" in str(SatelliteOffline("mac"))


async def _waiting_step(
    mac: set[str], *, scope: str | None = "mac", earlier_current: bool = False, **step: object
) -> tuple[int, int, _FakeWorkflowManager]:
    """A workflow on a step scoped to ``scope``, launched; returns (workflow, run, manager).

    ``earlier_current``: the agent's current run is an earlier execution of the
    same workflow run (as after a gate loop-back) when the step is launched.
    """
    wf_id, agents = await _seed_linear_workflow(
        kinds=["task", "task"], step_kwargs=[{"mcp_servers": scope, **step}, {}]
    )
    run_id = await _open_run_for(wf_id)
    if earlier_current:
        from precursor.backend.models import AgentSession

        async with SessionLocal() as session:
            earlier = (
                await session.execute(
                    select(AgentRun).where(
                        AgentRun.workflow_run_id == run_id, AgentRun.agent_id == agents[0]
                    )
                )
            ).scalar_one()
            agent = await session.get(AgentSession, agents[0])
            assert agent is not None
            agent.current_run_id = earlier.id
            await session.commit()
    manager = _FakeWorkflowManager()
    async with SessionLocal() as session:
        workflow = await session.get(Workflow, wf_id)
        assert workflow is not None
        first = await session.get(WorkflowStep, workflow.current_step_id)
        assert first is not None
        await _launch_step(session, manager, workflow, first, "the input")  # type: ignore[arg-type]
    return wf_id, run_id, manager


async def _attempts(run_id: int) -> list[WorkflowRunStep]:
    """Step 0's attempts, past the trace the run was seeded with (superseded)."""
    async with SessionLocal() as session:
        rows = await session.execute(
            select(WorkflowRunStep)
            .where(
                WorkflowRunStep.run_id == run_id,
                WorkflowRunStep.position == 0,
                WorkflowRunStep.status != "superseded",
            )
            .order_by(WorkflowRunStep.id)
        )
        return list(rows.scalars().all())


async def test_a_step_waits_for_its_satellite_then_starts(mac: set[str]) -> None:
    _wf, run_id, manager = await _waiting_step(mac)
    waiting = (await _attempts(run_id))[-1]
    assert waiting.status == "waiting" and waiting.waiting_for == "mac"
    assert waiting.waiting_until is not None
    assert manager.calls == []  # its agent hasn't started
    async with SessionLocal() as session:
        assert await satellite_wait.release_waiting(session, manager, "mac") == 0
    mac.add("mac")
    async with SessionLocal() as session:
        assert await satellite_wait.release_waiting(session, manager, "mac") == 1
        # A second trigger (the tick after the connect) starts nothing more.
        assert await satellite_wait.release_waiting(session, manager) == 0
    started = (await _attempts(run_id))[-1]
    assert started.status == "running" and started.waiting_for is None
    assert manager.calls == [(waiting.agent_id, "the input")]
    assert manager.runs == [waiting.agent_run_id]


@pytest.mark.parametrize(
    ("on_error", "after"), [("fail", "failed"), ("retry", "waiting"), ("continue", "next")]
)
async def test_a_step_out_of_time_fails_through_its_policy(
    mac: set[str], on_error: str, after: str
) -> None:
    wf_id, run_id, manager = await _waiting_step(mac, on_error=on_error, max_retries=1)
    async with SessionLocal() as session:
        row = (await _attempts(run_id))[-1]
        stored = await session.get(WorkflowRunStep, row.id)
        assert stored is not None
        stored.waiting_until = datetime.now(UTC) - timedelta(seconds=1)
        await session.commit()
        assert await satellite_wait.release_waiting(session, manager) == 1
    first, *rest = await _attempts(run_id)
    assert first.status == "failed" and "'mac' stayed offline" in (first.output_summary or "")
    async with SessionLocal() as session:
        failed_run = await session.get(AgentRun, first.agent_run_id)
        assert failed_run is not None and failed_run.status == "failed"
        workflow = await session.get(Workflow, wf_id)
        assert workflow is not None
    if after == "failed":
        assert workflow.status == "failed" and rest == []
        assert manager.calls == []
    elif after == "waiting":
        # The retry waits again, on a new attempt.
        assert workflow.status == "running" and [r.status for r in rest] == ["waiting"]
        assert manager.calls == []
    else:
        # Carried on: the next step (no satellite) starts.
        assert workflow.status == "running" and rest == []
        assert len(manager.calls) == 1 and manager.calls[0][0] != first.agent_id


async def test_no_wait_without_a_named_satellite_or_with_the_setting_off(mac: set[str]) -> None:
    _wf, run_id, manager = await _waiting_step(mac, scope=None)  # "all servers"
    assert (await _attempts(run_id))[-1].status == "running" and len(manager.calls) == 1
    async with SessionLocal() as session:
        session.add(AppSetting(key=satellite_wait.SETTING, value="0"))
        await session.commit()
    _wf, run_id, manager = await _waiting_step(mac)
    assert (await _attempts(run_id))[-1].status == "running" and len(manager.calls) == 1


async def test_a_cancelled_run_drops_its_waiting_step(mac: set[str]) -> None:
    wf_id, run_id, manager = await _waiting_step(mac)
    async with SessionLocal() as session:
        workflow = await session.get(Workflow, wf_id)
        assert workflow is not None
        workflow.status = "cancelled"
        await session.commit()
    mac.add("mac")
    async with SessionLocal() as session:
        assert await satellite_wait.release_waiting(session, manager) == 1
    assert (await _attempts(run_id))[-1].status == "cancelled"
    assert manager.calls == []


async def test_the_stall_watchdog_leaves_a_waiting_step_alone(mac: set[str]) -> None:
    from precursor.backend.services.agents import workflow as wf_mod

    wf_id, run_id, manager = await _waiting_step(mac)
    async with SessionLocal() as session:
        workflow = await session.get(Workflow, wf_id)
        assert workflow is not None
        workflow.step_timeout_seconds = 60
        row = await session.get(WorkflowRunStep, (await _attempts(run_id))[-1].id)
        assert row is not None
        row.started_at = datetime.now(UTC) - timedelta(hours=1)
        await session.commit()
        assert await wf_mod.sweep_stalled_steps(session, manager) == 0
    assert (await _attempts(run_id))[-1].status == "waiting"


async def test_the_wakeup_tool_takes_a_satellite(mac: set[str]) -> None:
    from precursor.backend.services import wakeup_tools

    topic_id = await _topic()
    arguments = {"prompt": "go on", "delay_seconds": 3600, "satellite": "mac"}
    result = await wakeup_tools.run_wakeup_tool(
        "topic", topic_id, wakeup_tools.SCHEDULE_WAKEUP, arguments
    )
    assert result["satellite"] == "mac" and "as soon as 'mac' is back" in result["note"]
    unknown = {**arguments, "satellite": "laptop"}
    refused = await wakeup_tools.run_wakeup_tool(
        "topic", topic_id, wakeup_tools.SCHEDULE_WAKEUP, unknown
    )
    assert "No satellite named 'laptop'" in refused["error"]


async def test_a_satellite_coming_back_wakes_both_kinds_of_waiting(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import asyncio

    from precursor.backend.services.satellites import online

    seen: list[str] = []

    async def broken() -> None:
        seen.append("wakeups")
        raise RuntimeError("ticker down")

    async def steps(name: str) -> None:
        seen.append(f"steps:{name}")

    monkeypatch.setattr(online, "_wakeups", broken)
    monkeypatch.setattr(online, "_steps", steps)
    online.on_back("mac")
    await asyncio.gather(*online._pending)
    assert seen == ["wakeups", "steps:mac"]  # one failing doesn't stop the other


async def test_while_a_step_waits_its_run_is_not_the_agents(mac: set[str]) -> None:
    """A message or a Stop sent to the agent must not land on the waiting step's run."""
    from precursor.backend.models import AgentSession

    _wf, run_id, manager = await _waiting_step(mac)
    waiting = (await _attempts(run_id))[-1]
    async with SessionLocal() as session:
        agent = await session.get(AgentSession, waiting.agent_id)
        assert agent is not None and agent.current_run_id != waiting.agent_run_id
    mac.add("mac")
    async with SessionLocal() as session:
        await satellite_wait.release_waiting(session, manager, "mac")
        agent = await session.get(AgentSession, waiting.agent_id)
        assert agent is not None and agent.current_run_id == waiting.agent_run_id


async def test_a_run_stopped_meanwhile_is_never_started_from_the_wait(mac: set[str]) -> None:
    _wf, run_id, manager = await _waiting_step(mac)
    waiting = (await _attempts(run_id))[-1]
    async with SessionLocal() as session:
        run = await session.get(AgentRun, waiting.agent_run_id)
        assert run is not None
        run.status = "cancelled"
        await session.commit()
    mac.add("mac")
    async with SessionLocal() as session:
        await satellite_wait.release_waiting(session, manager, "mac")
    assert manager.calls == []
    assert (await _attempts(run_id))[0].status == "failed"


async def test_a_paused_run_keeps_waiting_and_resume_leaves_no_run_behind(mac: set[str]) -> None:
    from precursor.backend.services.agents.workflow_engine.control import (
        pause_workflow,
        resume_workflow,
    )

    wf_id, run_id, manager = await _waiting_step(mac)
    first = (await _attempts(run_id))[-1]
    async with SessionLocal() as session:
        await pause_workflow(session, wf_id)
    mac.add("mac")
    async with SessionLocal() as session:
        assert await satellite_wait.release_waiting(session, manager) == 0
    assert (await _attempts(run_id))[-1].status == "waiting" and manager.calls == []
    mac.discard("mac")
    async with SessionLocal() as session:
        await resume_workflow(session, manager, wf_id)  # type: ignore[arg-type]
    attempts = await _attempts(run_id)
    assert [a.status for a in attempts] == ["waiting"]  # a new attempt, waiting again
    async with SessionLocal() as session:
        old_run = await session.get(AgentRun, first.agent_run_id)
        assert old_run is not None and old_run.status == "cancelled"


async def test_a_connect_and_a_tick_at_once_start_the_step_once(mac: set[str]) -> None:
    import asyncio

    _wf, _run_id, manager = await _waiting_step(mac)
    mac.add("mac")

    async def release(name: str | None) -> int:
        async with SessionLocal() as session:
            return await satellite_wait.release_waiting(session, manager, name)

    assert sorted(await asyncio.gather(release("mac"), release(None))) == [0, 1]
    assert len(manager.calls) == 1


async def test_a_satellite_coming_back_wakes_only_its_own_wakeups(mac: set[str]) -> None:
    def pair_laptop(state: store.RemoteAccessState) -> None:
        store.replace_satellite(state, "laptop")

    await store.update(pair_laptop)
    later = datetime.now(UTC) + timedelta(hours=2)
    first, second = await _topic(), await _topic()
    async with SessionLocal() as session:
        await wakeups.schedule(session, "topic", first, wake_at=later, prompt="a", satellite="mac")
        await wakeups.schedule(
            session, "topic", second, wake_at=later, prompt="b", satellite="laptop"
        )
        mac.add("mac")
        assert await wakeups.wake_returned(session, get_hub().online) == 1
        assert [w.satellite for w in await wakeups.due(session)] == ["mac"]


async def test_a_resume_and_a_connect_at_once_start_the_step_once(mac: set[str]) -> None:
    import asyncio

    from precursor.backend.services.agents.workflow_engine.control import (
        pause_workflow,
        resume_workflow,
    )

    wf_id, _run_id, manager = await _waiting_step(mac)
    async with SessionLocal() as session:
        await pause_workflow(session, wf_id)
    mac.add("mac")

    async def resume() -> None:
        async with SessionLocal() as session:
            await resume_workflow(session, manager, wf_id)  # type: ignore[arg-type]

    async def release() -> None:
        async with SessionLocal() as session:
            await satellite_wait.release_waiting(session, manager, "mac")

    await asyncio.gather(resume(), release())
    assert len(manager.calls) == 1  # the step's agent runs once


async def test_a_satellite_back_after_the_deadline_doesnt_start_the_step(mac: set[str]) -> None:
    """Reconnected between two ticks, or while the gateway was down: too late."""
    _wf, run_id, manager = await _waiting_step(mac)
    async with SessionLocal() as session:
        row = await session.get(WorkflowRunStep, (await _attempts(run_id))[-1].id)
        assert row is not None
        row.waiting_until = datetime.now(UTC) - timedelta(seconds=1)
        await session.commit()
    mac.add("mac")
    async with SessionLocal() as session:
        assert await satellite_wait.release_waiting(session, manager, "mac") == 1
    assert manager.calls == []
    failed = (await _attempts(run_id))[0]
    assert failed.status == "failed" and "'mac' stayed offline" in (failed.output_summary or "")


async def test_no_turn_ending_meanwhile_completes_a_waiting_step(mac: set[str]) -> None:
    """Not even one of an earlier execution of the same workflow run."""
    from precursor.backend.models import AgentSession
    from precursor.backend.services.agents.workflow_engine.advance import _consume_trace

    wf_id, run_id, _manager = await _waiting_step(mac, earlier_current=True)
    waiting = (await _attempts(run_id))[-1]
    async with SessionLocal() as session:
        agent = await session.get(AgentSession, waiting.agent_id)
        # The earlier execution of this workflow run isn't put back as the agent's.
        assert agent is not None and agent.current_run_id is None
        workflow = await session.get(Workflow, wf_id)
        assert workflow is not None
        step = await session.get(WorkflowStep, workflow.current_step_id)
        assert step is not None
        assert await _consume_trace(session, workflow, step, None) is False

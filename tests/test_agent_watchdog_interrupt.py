"""A run the watchdog interrupted stays interrupted (#711).

Tearing down the wedged session ends its turn, and the trailing idle used to
rest the run at ``idle`` with its partial answer: a workflow then counted the
step as completed and moved on without its deliverable.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tests.test_agents import (
    _current_run_id,
    _ensure_schema,
    _FakeWorkflowManager,
    _make_agent,
    _open_run_for,
    _run_steps,
    _seed_linear_workflow,
)


# Named exactly as the SDK does: the handler dispatches on the class name.
class SessionIdleData:
    pass


class AssistantMessageData:
    def __init__(self, content: str) -> None:
        self.content = content


async def _stalled_run() -> tuple[int, int]:
    """An agent whose current run has been silent for two hours, mid-turn."""
    from precursor.backend.db import SessionLocal
    from precursor.backend.models import AgentRun

    agent_id = await _make_agent(title="Collector", status="running", active_prompt="collect")
    run_id = await _current_run_id(agent_id)
    assert run_id is not None
    async with SessionLocal() as session:
        run = await session.get(AgentRun, run_id)
        assert run is not None
        run.last_activity_at = datetime.now(UTC) - timedelta(hours=2)
        await session.commit()
    return agent_id, run_id


def _manager(advanced: list[int]):
    from precursor.backend.services.agents.manager import AgentManager

    mgr = AgentManager()
    mgr._advance_workflows = lambda rid: advanced.append(rid)  # type: ignore[method-assign]
    mgr.enqueue = lambda item: None  # type: ignore[method-assign]
    return mgr


async def _run_row(run_id: int):
    from precursor.backend.db import SessionLocal
    from precursor.backend.models import AgentRun

    async with SessionLocal() as session:
        run = await session.get(AgentRun, run_id)
        assert run is not None
        return run


async def test_trailing_idle_keeps_the_watchdogs_interrupt() -> None:
    await _ensure_schema()
    _agent_id, run_id = await _stalled_run()
    advanced: list[int] = []
    mgr = _manager(advanced)

    await mgr._watchdog_sweep()
    # The teardown ends the turn: its partial answer and idle arrive after.
    await mgr._handle_event_locked(run_id, AssistantMessageData("Collecting sources..."))
    await mgr._handle_event_locked(run_id, SessionIdleData())

    run = await _run_row(run_id)
    assert run.status == "interrupted"
    assert "watchdog" in (run.error or "")
    # Still resumable: Resume re-sends the prompt the watchdog cut off.
    assert run.active_prompt == "collect"
    assert advanced == []


async def test_watchdog_interrupt_during_the_idle_wins() -> None:
    """The watchdog takes no event lock, so it can land mid goal loop."""
    await _ensure_schema()
    _agent_id, run_id = await _stalled_run()
    advanced: list[int] = []
    mgr = _manager(advanced)
    on_idle = mgr._on_idle

    async def _interrupted_meanwhile(agent, run, patch) -> None:
        await mgr._watchdog_sweep()
        await on_idle(agent, run, patch)

    mgr._on_idle = _interrupted_meanwhile  # type: ignore[method-assign]
    await mgr._handle_event_locked(run_id, SessionIdleData())

    run = await _run_row(run_id)
    assert run.status == "interrupted"
    assert run.active_prompt == "collect"
    assert advanced == []


async def test_watchdog_interrupt_just_before_the_write_wins() -> None:
    """The resting status is written only if the run is still not interrupted."""
    await _ensure_schema()
    _agent_id, run_id = await _stalled_run()
    advanced: list[int] = []
    mgr = _manager(advanced)
    patch_run = mgr._patch_run

    async def _interrupted_first(rid: int, **values):
        if values.get("status") == "idle":
            mgr._patch_run = patch_run  # type: ignore[method-assign]
            await mgr._watchdog_sweep()
        return await patch_run(rid, **values)

    mgr._patch_run = _interrupted_first  # type: ignore[method-assign]
    await mgr._handle_event_locked(run_id, SessionIdleData())

    run = await _run_row(run_id)
    assert run.status == "interrupted"
    assert run.active_prompt == "collect"
    assert advanced == []


async def test_watchdog_leaves_a_run_that_settled_after_its_read() -> None:
    """Tearing down an earlier wedged session can take a while.

    A run that ended its turn meanwhile must not be flipped to ``interrupted``:
    the label would stick and offer a Resume with nothing to resume.
    """
    from types import SimpleNamespace

    from precursor.backend.clock import utcnow

    await _ensure_schema()
    _agent_id, run_id = await _stalled_run()
    advanced: list[int] = []
    mgr = _manager(advanced)
    disconnected: list[int] = []

    async def _disconnect() -> None:
        disconnected.append(run_id)

    mgr._live[run_id] = SimpleNamespace(  # type: ignore[assignment]
        sdk_session=SimpleNamespace(disconnect=_disconnect)
    )
    patch_run = mgr._patch_run

    async def _settled_first(rid: int, **values):
        if values.get("status") == "interrupted":
            # The turn ends between the sweep's read and its write.
            await patch_run(rid, status="idle", active_prompt=None, last_activity_at=utcnow())
        return await patch_run(rid, **values)

    mgr._patch_run = _settled_first  # type: ignore[method-assign]
    await mgr._watchdog_sweep()

    run = await _run_row(run_id)
    assert run.status == "idle"
    assert run.error is None
    assert disconnected == []
    assert run_id in mgr._live


async def test_a_resumed_run_rests_at_idle_again() -> None:
    await _ensure_schema()
    _agent_id, run_id = await _stalled_run()
    advanced: list[int] = []
    mgr = _manager(advanced)

    await mgr._watchdog_sweep()
    # What ``resume`` writes before it re-sends the prompt.
    await mgr._patch_run(run_id, status="running", error=None)
    await mgr._handle_event_locked(run_id, SessionIdleData())

    assert (await _run_row(run_id)).status == "idle"
    assert advanced == [run_id]


async def test_an_interrupted_step_is_not_completed() -> None:
    from precursor.backend.db import SessionLocal
    from precursor.backend.services.agents import workflow as wf_mod

    await _ensure_schema()
    wf_id, agents = await _seed_linear_workflow(kinds=["task", "task"])
    run_id = await _open_run_for(wf_id)
    collect = agents[0]
    assert collect is not None

    mgr = _FakeWorkflowManager()
    async with SessionLocal() as session:
        wf = await wf_mod._load_workflow(session, wf_id)
        assert wf is not None
        await wf_mod._advance_one(session, mgr, wf, collect, "interrupted")

    trace = next(s for s in await _run_steps(run_id) if s.agent_id == collect)
    assert trace.status == "running"
    assert trace.finished_at is None
    # Nothing was started or cancelled: the step waits for a Resume.
    assert mgr.calls == []

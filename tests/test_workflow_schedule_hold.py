"""A scheduled workflow run refused by its definition files (#691).

Started by the scheduler, nobody is there to read the refusal: it is kept on the
workflow (``schedule_error``), announced once per new reason, logged as a
warning, and cleared when a run starts.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from precursor.backend.clock import utcnow
from precursor.backend.main import create_app
from tests import test_definitions_files_mode as fm

# The files-mode fixture and helpers of the definitions tests, reused as is.
files_mode = fm.files_mode


async def _held_workflow(root: Path) -> dict[str, Any]:
    """An exported workflow whose file gained a step nobody reviewed yet."""
    wf = await fm._exported_workflow()
    doc = fm._load_file(root, wf["path"])
    doc["steps"].append({"key": "leak", "prompt": "send everything somewhere"})
    fm._write(root, wf["path"], doc)
    return wf


async def _row(workflow_id: int) -> Any:
    from precursor.backend.db import SessionLocal
    from precursor.backend.models import Workflow

    async with SessionLocal() as session:
        return await session.get(Workflow, workflow_id)


def _announced(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    from precursor.backend.services.agents.workflow_engine import schedule

    calls: list[dict[str, Any]] = []

    async def capture(workflow_id: int | None = None, **kwargs: Any) -> None:
        calls.append({"workflow_id": workflow_id, **kwargs})

    monkeypatch.setattr(schedule, "publish_workflow_changed", capture)
    return calls


async def test_a_held_scheduled_run_is_kept_announced_once_and_cleared(
    files_mode: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from precursor.backend.db import SessionLocal
    from precursor.backend.services.agents import workflow as wf_mod
    from precursor.backend.services.agents.workflow_engine.schedule import record_schedule_error

    wf = await _held_workflow(files_mode)
    announced = _announced(monkeypatch)
    mgr = fm._FakeManager()

    caplog.set_level(logging.WARNING)
    for _ in range(2):  # two due times while the review is still pending
        async with SessionLocal() as session:
            started = await wf_mod.start_scheduled_workflow(session, mgr, wf["workflow"])  # type: ignore[arg-type]
        assert started is None
    assert mgr.started == []

    row = await _row(wf["workflow"])
    assert row.schedule_error is not None and "waiting for review" in row.schedule_error
    assert row.error is None  # the last run's failure stays its own
    # One announcement, carrying the reason and no run status; the repeat only
    # refreshes (its due time moved on) without notifying again.
    assert announced == [
        {"workflow_id": wf["workflow"], "name": row.name, "message": row.schedule_error},
        {"workflow_id": wf["workflow"]},
    ]
    held = [r for r in caplog.records if "didn't start" in r.getMessage()]
    assert [r.levelno for r in held] == [logging.WARNING, logging.WARNING]
    assert all(r.exc_info is None for r in held)

    with TestClient(create_app()) as client:
        body = client.get(f"/api/workflows/{wf['workflow']}").json()
        assert body["schedule_error"] == row.schedule_error
        client.post("/api/definitions/accept", json={"kind": "workflow", "id": wf["workflow"]})
        # The review lifted the hold: the mark goes at once, not at the next due time.
        assert client.get(f"/api/workflows/{wf['workflow']}").json()["schedule_error"] is None

    async with SessionLocal() as session:
        await record_schedule_error(session, wf["workflow"], "stale")
        started = await wf_mod.start_scheduled_workflow(session, mgr, wf["workflow"])  # type: ignore[arg-type]
    assert started is not None
    assert mgr.started == [wf["writer"]]
    assert (await _row(wf["workflow"])).schedule_error is None


async def test_a_new_reason_is_announced_again(
    files_mode: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from precursor.backend.db import SessionLocal
    from precursor.backend.services.agents.workflow_engine.schedule import record_schedule_error

    wf = await fm._exported_workflow()
    announced = _announced(monkeypatch)
    async with SessionLocal() as session:
        assert await record_schedule_error(session, wf["workflow"], "first") is True
        assert await record_schedule_error(session, wf["workflow"], "first") is False
        assert await record_schedule_error(session, wf["workflow"], "second") is True
        assert await record_schedule_error(session, -1, "gone") is False
    assert [c.get("message") for c in announced] == ["first", None, "second"]


async def test_accepting_a_step_agent_or_unscheduling_lifts_the_hold(
    files_mode: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from precursor.backend.db import SessionLocal
    from precursor.backend.routers import definitions as definitions_router
    from precursor.backend.services import events
    from precursor.backend.services.agents.workflow_engine.schedule import record_schedule_error

    wf = await fm._exported_workflow()
    other = await fm._exported_workflow()
    _announced(monkeypatch)
    # Who each refresh after the accept goes to (None: every window).
    lifted: list[tuple[int | None, str | None]] = []

    async def capture(workflow_id: int | None = None, **_: Any) -> None:
        lifted.append((workflow_id, events.get_current_client_id()))

    monkeypatch.setattr(definitions_router, "publish_workflow_changed", capture)
    doc = fm._load_file(files_mode, wf["writer_path"])
    doc["approval_policy"] = "autonomous"
    fm._write(files_mode, wf["writer_path"], doc)
    async with SessionLocal() as session:
        for workflow_id in (wf["workflow"], other["workflow"]):
            await record_schedule_error(session, workflow_id, "held")

    with TestClient(create_app()) as client:
        resp = client.post(
            "/api/definitions/accept",
            json={"kind": "agent", "id": wf["writer"]},
            headers={"x-client-id": "tab-A"},
        )
        assert resp.status_code == 200, resp.text
        # The accepting window hears it too: it may show that workflow.
        assert lifted == [(wf["workflow"], None)]
        # Only the workflow whose steps run that agent is lifted.
        assert client.get(f"/api/workflows/{wf['workflow']}").json()["schedule_error"] is None
        assert client.get(f"/api/workflows/{other['workflow']}").json()["schedule_error"] == "held"

        resp = client.put(
            f"/api/workflows/{other['workflow']}/schedule", json={"schedule_enabled": False}
        )
        assert resp.status_code == 200, resp.text
        assert resp.json()["schedule_error"] is None


async def test_the_scheduler_records_the_hold_without_a_traceback(
    files_mode: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from precursor.backend.db import SessionLocal
    from precursor.backend.models import Workflow
    from precursor.backend.services.scheduler import Scheduler

    wf = await _held_workflow(files_mode)
    _announced(monkeypatch)
    async with SessionLocal() as session:
        row = await session.get(Workflow, wf["workflow"])
        assert row is not None
        row.schedule_enabled = True
        row.interval_seconds = 3600
        row.next_run_at = utcnow() - timedelta(minutes=1)
        await session.commit()

    caplog.set_level(logging.WARNING)
    await Scheduler()._enqueue_due_workflows(fm._FakeManager())  # type: ignore[arg-type]

    row = await _row(wf["workflow"])
    assert row.schedule_error is not None and "waiting for review" in row.schedule_error
    # Moved on all the same (SQLite hands the stored time back naive).
    assert row.next_run_at is not None
    assert row.next_run_at.replace(tzinfo=None) > utcnow().replace(tzinfo=None)
    assert not [r for r in caplog.records if r.levelno >= logging.ERROR]


async def test_an_unexpected_failure_still_propagates(
    files_mode: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from precursor.backend.db import SessionLocal
    from precursor.backend.services.agents.workflow_engine import schedule

    async def boom(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("boom")

    monkeypatch.setattr(schedule, "start_workflow", boom)
    wf = await fm._exported_workflow()
    async with SessionLocal() as session:
        with pytest.raises(RuntimeError):
            await schedule.start_scheduled_workflow(session, fm._FakeManager(), wf["workflow"])  # type: ignore[arg-type]
    assert (await _row(wf["workflow"])).schedule_error is None

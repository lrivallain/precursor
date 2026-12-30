"""Where an agent or a workflow step runs, as the user chooses it (#703, v3d).

The second half of v3d: an agent created on a satellite, a workflow step set to
run on one (and waiting for it like any step that needs it), the definition
files saying so, the gateway's HTTP MCP servers bridged to an agent there, and
the satellite telling the gateway whether it can run agents.
"""

from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from precursor.backend.db import SessionLocal
from precursor.backend.models import AgentSession
from precursor.backend.schemas.definitions import AgentDefinition, WorkflowDefinition
from precursor.backend.services.agents.host_check import HostError
from precursor.backend.services.agents.spawn import spawn_agent
from precursor.backend.services.agents.workflow_engine import satellite_wait, steps
from precursor.backend.services.definitions import exporter, overlay, trust
from precursor.backend.services.satellite_node import link as satellite_link
from precursor.backend.services.satellites import files, http_bridge
from tests.test_mcp_sdk_v2 import _serve_app, _set_http_enabled
from tests.test_satellites import _online

WORK = "/Users/me/projects/x"


async def _spawn(**host: Any) -> AgentSession:
    async with SessionLocal() as session:
        return await spawn_agent(
            session,
            title="On the laptop",
            task_prompt="tidy",
            model=None,
            topic_id=None,
            chat_id=None,
            role=None,
            mcp_servers=None,
            autonomy_enabled=False,
            max_steps=12,
            approval_policy=None,
            token_budget=None,
            max_retries=0,
            blueprint_id=None,
            start=False,
            **host,
        )


async def test_an_agent_is_created_where_it_runs(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async with _online(monkeypatch, tmp_path):
        agent = await _spawn(satellite="mac", satellite_folder=f" {WORK} ")
        assert (agent.satellite, agent.satellite_folder) == ("mac", WORK)
        assert (await _spawn()).satellite is None
        for bad in ({"satellite": "laptop", "satellite_folder": WORK}, {"satellite": "mac"}):
            with pytest.raises(HostError):
                await _spawn(**bad)
        with pytest.raises(HostError, match="absolute"):
            await _spawn(satellite="mac", satellite_folder="~/x")


async def test_a_step_runs_where_it_says_and_waits_for_it(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def enabled(_session: Any) -> None:
        return None

    monkeypatch.setattr("precursor.backend.routers.workflows._require_enabled", enabled)
    async with _online(monkeypatch, tmp_path) as origin:
        agent = await _spawn()
        step = {"agent_id": agent.id, "satellite": "mac", "satellite_folder": WORK}
        async with httpx.AsyncClient(base_url=origin) as client:
            created = await client.post("/api/workflows", json={"name": "Laptop", "steps": [step]})
            assert created.status_code == 201, created.text
            saved = created.json()["steps"][0]
            assert (saved["satellite"], saved["satellite_folder"]) == ("mac", WORK)
            refused = await client.post(
                "/api/workflows", json={"name": "Nowhere", "steps": [{**step, "satellite": "pc"}]}
            )
            assert refused.status_code == 422 and "pc" in refused.json()["detail"]
    run = SimpleNamespace(
        use_mcp=True, use_skills=True, use_memory=True, mcp_servers=None, satellite=None
    )
    row = SimpleNamespace(
        use_mcp=None,
        use_skills=None,
        use_memory=None,
        mcp_servers=None,
        satellite="mac",
        satellite_folder=WORK,
    )
    workflow = SimpleNamespace(role=None, approval_policy=None)
    await steps._snapshot_step_overrides(run, workflow, row)  # type: ignore[arg-type]
    assert (run.satellite, run.satellite_folder) == ("mac", WORK)
    # Offline, it waits like a step scoped to its tools would.
    assert satellite_wait.needed(run) == ["mac"]  # type: ignore[arg-type]


def test_definition_files_say_where_it_runs() -> None:
    runs_on = {"satellite": "mac", "folder": WORK}
    defn = AgentDefinition(kind="agent", id="laptop", title="Laptop", runs_on=runs_on)
    columns = overlay.agent_columns(defn)
    assert (columns["satellite"], columns["satellite_folder"]) == ("mac", WORK)
    assert (
        overlay.agent_columns(AgentDefinition(kind="agent", id="g", title="G"))["satellite"] is None
    )
    assert exporter._runs_on("mac", WORK) == runs_on and exporter._runs_on(None, None) is None
    with pytest.raises(ValueError, match="absolute"):
        AgentDefinition(
            kind="agent", id="x", title="X", runs_on={"satellite": "mac", "folder": "x"}
        )
    # Moving to a satellite (or another folder there) is held for review.
    here = trust.agent_permissions(AgentDefinition(kind="agent", id="x", title="X"))
    there = trust.agent_permissions(defn)
    assert "runs on satellite 'mac' in " + WORK in trust._agent_changes(here, there)
    assert not [c for c in trust._agent_changes(there, here) if "satellite" in c]
    flow = {"kind": "workflow", "id": "w", "name": "W"}
    plain = WorkflowDefinition.model_validate({**flow, "steps": [{"key": "a", "prompt": "p"}]})
    moved = WorkflowDefinition.model_validate(
        {**flow, "steps": [{"key": "a", "prompt": "p", "runs_on": runs_on}]}
    )
    assert overlay.step_columns(moved, 0)["satellite"] == "mac"
    old, new = trust.workflow_permissions(plain), trust.workflow_permissions(moved)
    assert any("step 'a' runs on satellite 'mac'" in c for c in trust._workflow_changes(old, new))


async def test_the_satellite_says_whether_it_can_run_agents(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(satellite_link, "_has_cli", lambda: True)
    async with _online(monkeypatch, tmp_path):
        assert [(s.name, s.agents) for s in await files.listed()] == [("mac", True)]


async def test_an_http_server_reaches_an_agent_through_the_bridge(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """What the gateway runs for a satellite's agent: its HTTP server on stdio."""
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    async with _serve_app(monkeypatch) as (origin, _app):
        await _set_http_enabled(origin, True)
        try:
            argv, env = http_bridge.command(f"{origin}/mcp", {"X-Probe": "1"})
            assert argv == [sys.executable, "-m", http_bridge.MODULE]
            assert env[http_bridge.ENV_HEADERS] == '{"X-Probe": "1"}'
            server = StdioServerParameters(command=argv[0], args=argv[1:], env=env)
            async with stdio_client(server) as (read, write), ClientSession(read, write) as session:
                await session.initialize()
                tools = await session.list_tools()
                assert "precursor_info" in {t.name for t in tools.tools}
                result = await session.call_tool("precursor_info", {})
                assert result.is_error is False
        finally:
            await _set_http_enabled(origin, False)


async def test_a_step_s_run_on_a_satellite_stays_its_agent_s_current_run(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """An approval answered mid-step looks the run up: it must find the step's."""
    from precursor.backend.models import AgentRun, Workflow, WorkflowRun
    from precursor.backend.services.agents.runs import RunStore

    async with _online(monkeypatch, tmp_path):
        agent = await _spawn()  # runs on the gateway; its step on the laptop
        async with SessionLocal() as db:
            workflow = Workflow(name="Laptop")
            db.add(workflow)
            await db.flush()
            flow_run = WorkflowRun(workflow_id=workflow.id, run_number=1, status="running")
            db.add(flow_run)
            await db.flush()
            run = AgentRun(
                agent_id=agent.id,
                trigger="workflow",
                workflow_run_id=flow_run.id,
                status="needs_approval",
                satellite="mac",
                satellite_folder=WORK,
            )
            db.add(run)
            await db.flush()
            row = await db.get(AgentSession, agent.id)
            assert row is not None
            row.current_run_id = run.id
            await db.commit()

        async def open_run(_agent_id: int, *, trigger: str) -> None:
            raise AssertionError("the step's run was taken for a moved agent's")

        store = RunStore(SimpleNamespace(_agent_runs={}, _open_run=open_run))  # type: ignore[arg-type]
        resolved = await store.resolve_run(agent.id)
        assert resolved is not None and resolved.id == run.id


async def test_a_large_tool_result_crosses_the_bridge() -> None:
    """One SSE event past httpx2's 1 MiB default: the bridge uses the app's cap."""
    from mcp.client.session import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    from tests.test_mcp_sdk_v2 import _serve_sse_tool_result

    text = "x" * (3 * 1024 * 1024)
    async with _serve_sse_tool_result(text) as url:
        argv, env = http_bridge.command(url, {})
        server = StdioServerParameters(command=argv[0], args=argv[1:], env=env)
        async with stdio_client(server) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("big", {})
    assert result.content[0].text == text  # type: ignore[union-attr]


async def test_moving_an_agent_leaves_its_last_run_behind(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Even a workflow step's run: the next turn starts where it runs now."""
    from precursor.backend.models import AgentRun

    async with _online(monkeypatch, tmp_path) as origin:
        agent = await _spawn()
        async with SessionLocal() as db:
            run = AgentRun(agent_id=agent.id, trigger="manual", status="idle")
            db.add(run)
            await db.flush()
            row = await db.get(AgentSession, agent.id)
            assert row is not None
            row.current_run_id = run.id
            await db.commit()
        url = f"/api/agents/{agent.id}/host"
        async with httpx.AsyncClient(base_url=origin) as client:
            same = await client.put(url, json={"satellite": None})
            assert same.status_code == 200
            async with SessionLocal() as db:
                assert (await db.get(AgentSession, agent.id)).current_run_id == run.id  # type: ignore[union-attr]
            moved = await client.put(url, json={"satellite": "mac", "folder": WORK})
            assert moved.status_code == 200
        async with SessionLocal() as db:
            assert (await db.get(AgentSession, agent.id)).current_run_id is None  # type: ignore[union-attr]

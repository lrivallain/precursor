"""Working folders of agents and stdio MCP servers (#715).

Covers: the folders sit under ``<data_dir>/work`` with a safe name; Precursor's
own Python servers keep the app's directory; the sweep removes deleted agents'
folders and stale top-level entries of idle agents as a whole, leaves running
agents, fresh entries, MCP folders and the folders themselves alone, previews
with ``dry_run`` and never follows a link or junction out of the tree; the
agent session, both MCP paths and the agents preamble use the folders.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from sqlalchemy import delete

from precursor.backend.config import Settings, get_settings
from precursor.backend.db import SessionLocal
from precursor.backend.models import AgentRun, AgentSession
from precursor.backend.services import work_dirs
from precursor.backend.services.work_dirs import (
    agent_dir_in_use,
    agent_work_dir,
    claim_agent_dir,
    folder_name,
    mcp_folder_name,
    mcp_work_dir,
    prune_work_dirs,
    stdio_cwd,
)
from tests.support import init_db

_OLD = time.time() - 40 * 86_400
_REAL_AGE = work_dirs._age


@pytest.fixture(autouse=True)
def _age_is_mtime(monkeypatch: Any) -> None:
    # Creation time can't be set back, so the tests age files by mtime alone;
    # ``test_age_takes_the_latest_timestamp`` covers the real rule.
    monkeypatch.setattr(work_dirs, "_age", lambda st: st.st_mtime)


def _settings(tmp_path: Path, days: int = 30) -> Settings:
    return get_settings().model_copy(
        update={"data_dir": str(tmp_path), "work_dir_retention_days": days}
    )


def _write(path: Path, *, old: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("x" * 10)
    if old:
        os.utime(path, (_OLD, _OLD))
        for parent in path.parents:
            if parent.name == "work" or "work" not in parent.parts:
                break
            os.utime(parent, (_OLD, _OLD))
    return path


async def _agents(*statuses: str, older_run: str | None = None) -> list[str]:
    """One agent per status, its current run in that status.

    ``older_run`` gives each agent an older run too, in that status: the agent's
    own ``status`` mirrors only the current run.
    """
    init_db()
    async with SessionLocal() as session:
        await session.execute(delete(AgentRun))
        await session.execute(delete(AgentSession))
        rows = [AgentSession(title=s, task_prompt="x", status=s) for s in statuses]
        session.add_all(rows)
        await session.flush()
        for row, status in zip(rows, statuses, strict=True):
            if older_run is not None:
                session.add(AgentRun(agent_id=row.id, status=older_run))
                await session.flush()
            current = AgentRun(agent_id=row.id, status=status)
            session.add(current)
            await session.flush()
            row.current_run_id = current.id
        await session.commit()
        return [row.public_id for row in rows]


def _seen_orphaned(folder: Path) -> None:
    """As if an earlier sweep had first found ``folder`` orphaned 40 days ago."""
    _write(folder / work_dirs._ORPHAN_MARKER, old=True)


def _link(link: Path, target: Path) -> None:
    link.parent.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))  # no privilege needed
    else:
        link.symlink_to(target, target_is_directory=True)


def test_folders_live_under_the_data_dir(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    assert agent_work_dir("ab-12", settings) == tmp_path.resolve() / "work" / "agents" / "ab-12"
    server = mcp_work_dir("plugin:my/server", settings)
    assert server is not None and server.parent == tmp_path.resolve() / "work" / "mcp"
    assert server.name.startswith("plugin_my_server-")
    # Names that fold to the same text still get folders of their own.
    names = {mcp_folder_name(n) for n in ("plugin.cache", "plugin.cache_", "a/b", "a:b", "a_b")}
    assert len(names) == 5
    assert server is not None and server.is_dir()
    assert folder_name("..") == "_"
    assert folder_name("nul") == "_nul"
    assert folder_name("COM1.txt") == "_COM1.txt"
    assert folder_name("aux.tools") == "_aux.tools"


def test_a_folder_that_cannot_be_made_is_skipped(tmp_path: Path) -> None:
    # A file where the folder should go: the caller falls back to inheriting.
    _write(tmp_path / "work")
    assert mcp_work_dir("x", _settings(tmp_path)) is None


def test_module_servers_keep_the_app_directory(monkeypatch: Any, tmp_path: Path) -> None:
    monkeypatch.setattr(work_dirs, "get_settings", lambda: _settings(tmp_path))
    own = ["-m", "precursor.backend.services.mcp.precursor_server"]
    assert stdio_cwd("precursor", True, sys.executable, own) is None
    # A plugin's module server reads the app's settings the same way.
    assert stdio_cwd("kanban.board", True, sys.executable, ["-m", "kanban.mcp_server"]) is None
    # A user server never does, whatever it runs.
    assert stdio_cwd("mine", False, sys.executable, own) is not None
    assert stdio_cwd("npx", True, "npx", ["-y", "@playwright/mcp"]) is not None


def test_age_takes_the_latest_timestamp() -> None:
    assert _REAL_AGE(SimpleNamespace(st_mtime=1.0, st_ctime=5.0)) == 5.0  # type: ignore[arg-type]
    assert _REAL_AGE(SimpleNamespace(st_mtime=9.0, st_ctime=5.0, st_birthtime=7.0)) == 9.0  # type: ignore[arg-type]


async def test_sweep_removes_deleted_agents_and_stale_entries(tmp_path: Path) -> None:
    done, running = await _agents("completed", "running")
    settings = _settings(tmp_path)
    agents = tmp_path / "work" / "agents"
    gone = _write(agents / "deleted-agent" / "a.txt", old=True)
    _seen_orphaned(gone.parent)
    recent_orphan = _write(agents / "maybe-other-db" / "a.txt")
    old = _write(agents / done / "out" / "old.png", old=True)
    old_file = _write(agents / done / "old.txt", old=True)
    mixed_old = _write(agents / done / "repo" / "old.py", old=True)
    mixed_new = _write(agents / done / "repo" / "new.py")
    live_old = _write(agents / running / "old.json", old=True)
    mcp_old = _write(tmp_path / "work" / "mcp" / "server" / "state.json", old=True)

    preview = await prune_work_dirs(dry_run=True, settings=settings)
    # The orphan's marker file counts as one of them.
    assert (preview.rows, preview.bytes) == (4, 40)
    assert gone.exists() and old.exists()

    result = await prune_work_dirs(settings=settings)
    assert result.rows == 4
    assert not gone.parent.exists()
    assert recent_orphan.exists()  # a week's grace: maybe another database
    assert not old.parent.exists() and not old_file.exists()
    assert (agents / done).is_dir()
    assert mixed_old.exists() and mixed_new.exists()  # a tree goes whole or not at all
    assert live_old.exists() and mcp_old.exists()


async def test_zero_retention_keeps_files_but_drops_deleted_agents(tmp_path: Path) -> None:
    (done,) = await _agents("completed")
    agents = tmp_path / "work" / "agents"
    gone = _write(agents / "deleted-agent" / "a.txt", old=True)
    _seen_orphaned(gone.parent)
    old = _write(agents / done / "old.txt", old=True)

    result = await prune_work_dirs(settings=_settings(tmp_path, days=0))
    assert result.rows == 2  # the file and the orphan marker
    assert not gone.exists() and old.exists()


async def test_sweep_never_follows_links(tmp_path: Path) -> None:
    (done,) = await _agents("completed")
    outside = tmp_path / "outside"
    kept = _write(outside / "precursor.db.bak", old=True)
    agents = tmp_path / "work" / "agents"
    try:
        _link(agents / done / "data", outside)  # inside an idle agent's folder
        _link(agents / "not-an-agent", outside)  # at the top level
    except OSError:
        pytest.skip("links can't be made here")

    result = await prune_work_dirs(settings=_settings(tmp_path))
    assert result.rows == 0
    assert kept.exists()


async def test_no_work_dir_is_a_no_op(tmp_path: Path) -> None:
    result = await prune_work_dirs(settings=_settings(tmp_path))
    assert (result.rows, result.bytes) == (0, 0)


def test_agent_mcp_configs_carry_their_folder(monkeypatch: Any, tmp_path: Path) -> None:
    from precursor.backend.services.agents import runtime
    from precursor.backend.services.agents.mcp_config import entry_to_sdk_config
    from precursor.backend.services.mcp.client import MCPServerEntry

    if not runtime.sdk_installed():
        pytest.skip("microsoft-copilot-sdk not installed")
    monkeypatch.setattr(work_dirs, "get_settings", lambda: _settings(tmp_path))
    sdk = runtime.load_sdk()
    entry = MCPServerEntry(name="local", transport="stdio", command="node", builtin=False)
    config = json.loads(json.dumps(entry_to_sdk_config(sdk, entry, "")))
    assert config["working_directory"] == str(
        tmp_path.resolve() / "work" / "mcp" / mcp_folder_name("local")
    )
    own = MCPServerEntry(
        name="kanban.board",
        transport="stdio",
        command=sys.executable,
        args=["-m", "kanban.mcp_server"],
        plugin_id="kanban",
    )
    # Explicit, or it would start in the agent's own folder.
    assert entry_to_sdk_config(sdk, own, "")["working_directory"] == os.getcwd()


async def test_stdio_servers_start_in_their_folder(monkeypatch: Any, tmp_path: Path) -> None:
    from precursor.backend.services.mcp import session_open
    from precursor.backend.services.mcp.client import MCPServerEntry

    seen: list[Any] = []

    class _Stop(Exception):
        pass

    def fake_stdio_client(params: Any) -> Any:
        seen.append(params)
        raise _Stop

    monkeypatch.setattr(work_dirs, "get_settings", lambda: _settings(tmp_path))
    monkeypatch.setattr(session_open, "stdio_client", fake_stdio_client)
    entry = MCPServerEntry(name="local", transport="stdio", command="node")
    with pytest.raises(_Stop):
        async with session_open.transport_session(entry):
            pass
    assert Path(seen[0].cwd) == tmp_path.resolve() / "work" / "mcp" / mcp_folder_name("local")


def test_preamble_names_the_working_folder(monkeypatch: Any, tmp_path: Path) -> None:
    from precursor.backend.services.agents import prompting

    settings = _settings(tmp_path, days=12)
    monkeypatch.setattr(work_dirs, "get_settings", lambda: settings)
    monkeypatch.setattr(prompting, "get_settings", lambda: settings)
    hint = prompting.working_folder_hint("ab-12", workspace_tools=True)
    assert str(tmp_path.resolve() / "work" / "agents" / "ab-12") in hint
    assert "12 days" in hint and "workspace tools" in hint
    assert "workspace tools" not in prompting.working_folder_hint("ab-12", workspace_tools=False)


async def test_an_older_live_run_keeps_the_folder(tmp_path: Path) -> None:
    # The current run completed, but an older one (another workflow step) runs.
    (agent,) = await _agents("completed", older_run="running")
    old = _write(tmp_path / "work" / "agents" / agent / "in-use.json", old=True)

    result = await prune_work_dirs(settings=_settings(tmp_path))
    assert result.rows == 0 and old.exists()


async def test_a_turn_started_after_the_plan_keeps_the_folder(
    monkeypatch: Any, tmp_path: Path
) -> None:
    (agent,) = await _agents("completed")
    old = _write(tmp_path / "work" / "agents" / agent / "in-use.json", old=True)
    plan = work_dirs._plan

    async def plan_then_turn(*args: Any, **kwargs: Any) -> Any:
        result = await plan(*args, **kwargs)
        await claim_agent_dir(agent)  # the agent starts a turn meanwhile
        return result

    monkeypatch.setattr(work_dirs, "_plan", plan_then_turn)
    result = await prune_work_dirs(settings=_settings(tmp_path))
    assert result.rows == 0 and old.exists()


async def test_a_turn_waits_while_its_folder_is_swept() -> None:
    import asyncio

    assert work_dirs._begin_sweep("being-swept", since=time.time() + 60)
    claim = asyncio.create_task(claim_agent_dir("being-swept"))
    await asyncio.sleep(0.25)
    assert not claim.done()
    work_dirs._end_sweep("being-swept")
    await asyncio.wait_for(claim, 2)
    # Opened now: the next sweep planned before this leaves it alone.
    assert not work_dirs._begin_sweep("being-swept", since=time.time() - 60)


def test_an_agent_mcp_server_without_a_folder_keeps_the_app_dir(
    monkeypatch: Any, tmp_path: Path
) -> None:
    from precursor.backend.services.agents import mcp_config

    monkeypatch.setattr(mcp_config, "mcp_work_dir", lambda _name: None)
    config = mcp_config._working_directory("local", False, "node", [])
    # Never left out: the server would then start in the agent's swept folder.
    assert config == {"working_directory": os.getcwd()}


async def test_a_turn_in_setup_keeps_the_folder(tmp_path: Path) -> None:
    # Claim, then plan, then the run's "running" commit: the plan still read
    # the run as idle, so the reservation is what protects the folder.
    (agent,) = await _agents("completed")
    old = _write(tmp_path / "work" / "agents" / agent / "in-use.json", old=True)
    settings = _settings(tmp_path)
    async with agent_dir_in_use(agent):
        plan = await work_dirs._plan(work_dirs.work_root(settings), 30, SessionLocal)
        assert (await prune_work_dirs(settings=settings)).rows == 0
    # Released after the commit: the plan made during the setup still skips it.
    assert work_dirs._apply(plan, dry_run=False).rows == 0
    assert old.exists()


async def test_an_old_folder_of_another_database_waits_a_week(tmp_path: Path) -> None:
    # Started once on another database: this agent's folder is old, but its
    # agent was only just found missing.
    await _agents("completed")
    other = _write(tmp_path / "work" / "agents" / "from-the-real-db" / "a.txt", old=True)
    settings = _settings(tmp_path, days=0)

    assert (await prune_work_dirs(dry_run=True, settings=settings)).rows == 0
    assert not (other.parent / work_dirs._ORPHAN_MARKER).exists()  # a preview marks nothing
    assert (await prune_work_dirs(settings=settings)).rows == 0
    assert other.exists() and (other.parent / work_dirs._ORPHAN_MARKER).exists()
    _seen_orphaned(other.parent)  # a week and more later
    assert (await prune_work_dirs(settings=settings)).rows == 2
    assert not other.parent.exists()


async def test_an_agent_that_turns_up_again_loses_its_orphan_mark(tmp_path: Path) -> None:
    (agent,) = await _agents("completed")
    folder = tmp_path / "work" / "agents" / agent
    _seen_orphaned(folder)  # missing from the database the app ran on last week
    await prune_work_dirs(settings=_settings(tmp_path, days=0))
    assert folder.is_dir() and not (folder / work_dirs._ORPHAN_MARKER).exists()


async def test_a_rewind_holds_the_folder(monkeypatch: Any) -> None:
    from precursor.backend.services.agents import rewind

    (agent,) = await _agents("completed")
    seen: list[bool] = []

    async def held(*_args: Any) -> Any:
        seen.append(folder_name(agent) in work_dirs._active)
        return "done"

    class _Manager:
        async def _load(self, _agent_id: int) -> Any:
            return SimpleNamespace(public_id=agent)

    monkeypatch.setattr(rewind, "_rewind_held", held)
    assert await rewind.rewind(_Manager(), 1, "x") == "done"  # type: ignore[arg-type]
    assert seen == [True] and folder_name(agent) not in work_dirs._active


async def test_marks_go_for_running_agents_but_not_in_a_preview(tmp_path: Path) -> None:
    idle, running = await _agents("completed", "running")
    agents = tmp_path / "work" / "agents"
    for agent in (idle, running):
        _seen_orphaned(agents / agent)
    settings = _settings(tmp_path, days=0)

    await prune_work_dirs(dry_run=True, settings=settings)
    assert all((agents / a / work_dirs._ORPHAN_MARKER).exists() for a in (idle, running))
    await prune_work_dirs(settings=settings)
    assert not any((agents / a / work_dirs._ORPHAN_MARKER).exists() for a in (idle, running))

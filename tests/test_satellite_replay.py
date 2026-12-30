"""A call sent again after a short drop is answered, never run twice (#703, v3e).

The satellite keeps a journal of the calls it ran, by the id the gateway gave
each one; after a drop, the gateway waits for the same satellite process (its
``boot_id``) and sends the call again with that id. The real link runs here:
a gateway app, a paired satellite, a slow tool released by the test.
"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from mcp.server.mcpserver import MCPServer
from mcp.types import CallToolRequestParams

from precursor.backend.services.mcp.client import get_mcp_client_manager
from precursor.backend.services.satellite_node import journal
from precursor.backend.services.satellite_node import link as satellite_link
from precursor.backend.services.satellite_node.tools import build_server
from precursor.backend.services.satellites import calls
from precursor.backend.services.satellites.hub import SatelliteCallLost, get_hub
from tests.test_satellites import _gateway, _pair, _until

ID = "ab" * 16


class _Slow:
    """A tool that runs until the test releases it, counting its runs."""

    def __init__(self) -> None:
        self.runs: list[str] = []
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    def factory(self, data_dir: str | Path) -> MCPServer:
        server = build_server(data_dir)

        @server.tool()
        async def slow() -> str:
            self.runs.append("slow")
            self.started.set()
            try:
                await self.release.wait()
            except asyncio.CancelledError:
                self.runs.append("stopped")
                raise
            return "done"

        return server


@asynccontextmanager
async def _satellite(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, slow: _Slow
) -> AsyncIterator[Callable[[satellite_link.SatelliteLink | None], Any]]:
    """A gateway with ``mac`` paired; yields ``connect(link=None)``, which
    (re)connects that satellite process, or a new one, and waits until online."""
    async with _gateway(monkeypatch) as (_origin, _tunnel):
        await _pair(_origin, tmp_path / "sat")
        runners: list[asyncio.Task[None]] = []

        async def connect(
            process: satellite_link.SatelliteLink | None = None,
        ) -> satellite_link.SatelliteLink:
            process = process or satellite_link.SatelliteLink(
                tmp_path / "sat", server_factory=slow.factory
            )
            runners.append(asyncio.create_task(process.run_once()))
            await _until(lambda: get_hub().online("mac"))
            return process

        try:
            yield connect
        finally:
            slow.release.set()
            for runner in runners:
                runner.cancel()


async def _drop() -> None:
    """The link drops (a Wi-Fi blip): the gateway closes its end."""
    link = get_hub().link("mac")
    assert link is not None
    await link.close(1011, "dropped")
    await _until(lambda: not get_hub().online("mac"))


async def test_a_call_running_when_the_link_drops_returns_once_it_ends(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    slow = _Slow()
    async with _satellite(monkeypatch, tmp_path, slow) as connect:
        process = await connect()
        assert get_hub().link("mac").replay  # type: ignore[union-attr]
        bundle = await get_mcp_client_manager().acquire(["mac"])
        try:
            call = asyncio.create_task(bundle.call_tool("mac", "slow", {}))
            await asyncio.wait_for(slow.started.wait(), 10)
            await _drop()
            await connect(process)  # the same process: it kept the call running
            slow.release.set()
            result = await asyncio.wait_for(call, 20)
        finally:
            await bundle.aclose()
    assert not result.is_error and result.content[0].text == "done"
    assert slow.runs == ["slow"]


async def test_a_restarted_satellite_leaves_the_outcome_unknown(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    slow = _Slow()
    async with _satellite(monkeypatch, tmp_path, slow) as connect:
        await connect()
        bundle = await get_mcp_client_manager().acquire(["mac"])
        try:
            call = asyncio.create_task(bundle.call_tool("mac", "slow", {}))
            await asyncio.wait_for(slow.started.wait(), 10)
            await _drop()
            await connect()  # a new process: another boot_id, another journal
            with pytest.raises(SatelliteCallLost, match="may have run"):
                await asyncio.wait_for(call, 20)
        finally:
            await bundle.aclose()
    assert slow.runs == ["slow"]  # never sent to the new process


async def test_a_satellite_without_a_journal_keeps_the_old_answer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    slow = _Slow()
    async with _satellite(monkeypatch, tmp_path, slow) as connect:
        process = await connect()
        link = get_hub().link("mac")
        assert link is not None
        link.replay = False  # what an older satellite's hello says
        bundle = await get_mcp_client_manager().acquire(["mac"])
        try:
            call = asyncio.create_task(bundle.call_tool("mac", "slow", {}))
            await asyncio.wait_for(slow.started.wait(), 10)
            await _drop()
            with pytest.raises(SatelliteCallLost):
                await asyncio.wait_for(call, 5)  # at once: no wait for it
            await connect(process)
        finally:
            await bundle.aclose()
    assert slow.runs == ["slow", "stopped"]  # as before: the drop cut it short


# --- The journal ------------------------------------------------------------


def _params(meta: dict[str, Any] | None) -> CallToolRequestParams:
    return CallToolRequestParams.model_validate(
        {"name": "x", "arguments": {}, **({"_meta": meta} if meta is not None else {})}
    )


def test_only_a_well_formed_id_is_journaled() -> None:
    assert journal.call_id_of(_params({journal.CALL_ID_KEY: ID})) == ID
    for meta in (None, {}, {journal.CALL_ID_KEY: "nope"}, {journal.CALL_ID_KEY: ID.upper()}):
        assert journal.call_id_of(_params(meta)) is None
    assert calls.CALL_ID_KEY == journal.CALL_ID_KEY


async def test_one_id_runs_once_however_often_it_is_asked() -> None:
    book = journal.Journal()
    runs: list[int] = []
    gate = asyncio.Event()

    async def work() -> str:
        runs.append(1)
        await gate.wait()
        return "result"

    first = asyncio.create_task(book.run(ID, "x", work))
    second = asyncio.create_task(book.run(ID, "x", work))  # while it runs
    await asyncio.sleep(0)
    first.cancel()  # the session that sent it dropped: the call runs on
    gate.set()
    assert await second == "result"
    assert await book.run(ID, "x", work) == "result"  # after it ended: what was kept
    assert runs == [1]


async def test_the_journal_forgets_with_time_and_within_its_caps(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = [0.0]
    book = journal.Journal(clock=lambda: now[0])

    async def done() -> Any:
        return SimpleNamespace(model_dump_json=lambda: "x" * 1000)

    await book.run("a" * 32, "x", done)
    now[0] = journal.TTL_SECONDS
    await book.run("b" * 32, "x", done)
    assert len(book) == 1  # the first expired
    monkeypatch.setattr(journal, "MAX_ENTRIES", 3)
    for n in range(5):
        await book.run(f"{n:032x}", "x", done)
    assert len(book) == 3
    # Its result gave way to the caps: asked again, it says it ran, never reruns.
    again = await book.run(f"{0:032x}", "x", done)
    assert again.is_error and again.content[0].text == journal.RAN_ALREADY
    monkeypatch.setattr(journal, "MAX_BYTES", 2500)
    await book.run("c" * 32, "x", done)
    assert len(book) == 2  # 1000 bytes each
    gate = asyncio.Event()

    async def running() -> str:
        await gate.wait()
        return "late"

    monkeypatch.setattr(journal, "MAX_ENTRIES", 0)
    pending = asyncio.create_task(book.run("d" * 32, "x", running))
    await asyncio.sleep(0)
    assert len(book) >= 1  # a running call is never dropped
    gate.set()
    assert await pending == "late"


async def test_the_gateway_waits_for_the_same_process_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    hub = get_hub()
    old = SimpleNamespace(name="sat-x", replay=True, boot_id="one")
    monkeypatch.setattr(calls, "REPLAY_WAIT_SECONDS", 1.0)
    same = SimpleNamespace(name="sat-x", replay=True, boot_id="one", close=None)
    waiting = asyncio.create_task(calls._back(old))  # type: ignore[arg-type]
    await asyncio.sleep(0)
    await hub.attach(same)  # type: ignore[arg-type]
    try:
        assert await waiting is same
        restarted = SimpleNamespace(name="sat-x", replay=True, boot_id="two")
        await hub.attach(restarted)  # type: ignore[arg-type]
        assert await calls._back(old) is None  # type: ignore[arg-type]
    finally:
        await hub.detach(hub.link("sat-x"))  # type: ignore[arg-type]
    monkeypatch.setattr(calls, "REPLAY_WAIT_SECONDS", 0.05)
    assert await calls._back(old) is None  # type: ignore[arg-type]


async def test_a_stopped_call_or_another_tool_is_never_run_again() -> None:
    book = journal.Journal()
    gate = asyncio.Event()

    async def work() -> str:
        await gate.wait()
        return "result"

    first = asyncio.create_task(book.run(ID, "slow", work))
    await asyncio.sleep(0)
    book.cancel_running()  # sharing paused
    stopped = await first
    assert stopped.is_error and stopped.content[0].text == journal.STOPPED
    assert (await book.run(ID, "slow", work)).content[0].text == journal.STOPPED
    other = await book.run(ID, "run_command", work)
    assert other.is_error and other.content[0].text == journal.OTHER_TOOL


async def test_pausing_sharing_stops_a_running_call(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(calls, "REPLAY_WAIT_SECONDS", 0.5)
    slow = _Slow()
    async with _satellite(monkeypatch, tmp_path, slow) as connect:
        process = await connect()
        bundle = await get_mcp_client_manager().acquire(["mac"])
        try:
            call = asyncio.create_task(bundle.call_tool("mac", "slow", {}))
            await asyncio.wait_for(slow.started.wait(), 10)
            await process.pause()
            with pytest.raises(SatelliteCallLost):
                await asyncio.wait_for(call, 10)  # paused: it doesn't come back
        finally:
            await bundle.aclose()
    assert slow.runs == ["slow", "stopped"]


async def test_while_sharing_is_paused_no_call_starts() -> None:
    book = journal.Journal()

    async def work() -> str:
        return "ran"

    book.close()
    refused = await book.run(ID, "x", work)
    assert refused.is_error and refused.content[0].text == journal.CLOSED
    book.reopen()
    assert await book.run(ID, "x", work) == "ran"


async def test_unexpired_marks_are_kept_and_new_calls_refused_past_them(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(journal, "MAX_ENTRIES", 1)
    monkeypatch.setattr(journal, "MAX_MARKS", 3)
    book = journal.Journal(clock=lambda: 0.0)

    async def done() -> str:
        return "ran"

    for n in range(3):
        assert await book.run(f"{n:032x}", "x", done) == "ran"
    full = await book.run(f"{9:032x}", "x", done)  # nothing forgotten early: refused
    assert full.is_error and full.content[0].text == journal.FULL
    first = await book.run(f"{0:032x}", "x", done)
    assert first.is_error and first.content[0].text == journal.RAN_ALREADY


async def test_a_replay_only_goes_to_the_process_that_knows_the_call(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sent: list[Any] = []

    class _Worker:
        alive = True

        async def call(self, raw_name: str, args: dict[str, Any], **meta: Any) -> str:
            sent.append(meta)
            return "answered"

    async def ensure(_server: str) -> _Worker:
        return _Worker()

    tools = SimpleNamespace(ensure_server=ensure)
    back = SimpleNamespace(name="sat-y")
    other = SimpleNamespace(name="sat-y")
    hub = get_hub()
    await hub.attach(other)  # type: ignore[arg-type]
    try:
        with pytest.raises(SatelliteCallLost):  # restarted after it was checked
            await calls._replay(tools, back, "slow", {}, {"k": "v"})  # type: ignore[arg-type]
        assert sent == []
        await hub.attach(back)  # type: ignore[arg-type]
        assert await calls._replay(tools, back, "slow", {}, {"k": "v"}) == "answered"  # type: ignore[arg-type]
        assert sent == [{"meta": {"k": "v"}}]

        async def gone(_server: str) -> None:
            raise RuntimeError("offline again")

        with pytest.raises(SatelliteCallLost):  # never "nothing was sent, try again"
            await calls._replay(SimpleNamespace(ensure_server=gone), back, "slow", {}, None)  # type: ignore[arg-type]
    finally:
        await hub.detach(hub.link("sat-y"))  # type: ignore[arg-type]

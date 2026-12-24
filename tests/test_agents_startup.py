"""Starting the Copilot client, and recovering when it doesn't start.

An SDK upgrade pinned a CLI version that wasn't cached, so the probe fell back
to a ``copilot`` on ``PATH`` speaking an older protocol. The client failed at
boot, nothing retried it, and every turn failed with "Agents runtime not
available: ready (...)", quoting the probe instead of the real error.
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from precursor.backend.services.agents import provision, runtime, startup
from precursor.backend.services.agents.manager import AgentManager

_MISMATCH = (
    "SDK protocol version mismatch: SDK supports versions 4-4, but server reports version 3."
)


class _Client:
    def __init__(self, error: str | None) -> None:
        self._error = error
        self.stopped = False

    async def start(self) -> None:
        if self._error:
            raise RuntimeError(self._error)

    async def stop(self) -> None:
        self.stopped = True


@pytest.fixture
def clients(monkeypatch: pytest.MonkeyPatch) -> list[str | None]:
    """Errors the next spawned clients raise on start (``None`` = starts)."""
    queue: list[str | None] = []
    monkeypatch.setattr(runtime, "load_sdk", lambda: object())
    monkeypatch.setattr(runtime, "build_client", lambda _sdk: _Client(queue.pop(0)))
    return queue


async def test_a_protocol_mismatch_asks_for_the_sdk_cli_without_downloading_it(
    clients: list[str | None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The CLI is ~100 MB: the fix is offered in Settings, never fetched unasked."""
    clients.extend([_MISMATCH, None])
    monkeypatch.setattr(runtime, "sdk_cached_cli_path", lambda: None)
    monkeypatch.setattr(provision, "_download", lambda: pytest.fail("downloaded"))

    mgr = AgentManager()
    assert not await mgr._start_client()

    assert mgr._client is None
    assert mgr.cli_outdated
    with pytest.raises(RuntimeError, match="install the Copilot CLI from Settings"):
        mgr._require_ready()

    # Once installed, the next start uses it and clears the flag.
    assert await mgr._start_client()
    assert mgr._starter.error is None
    assert not mgr._starter.cli_outdated


async def test_a_mismatch_with_the_sdk_cli_cached_is_not_offered_an_install(
    clients: list[str | None], monkeypatch: pytest.MonkeyPatch
) -> None:
    clients.append(_MISMATCH)
    monkeypatch.setattr(runtime, "sdk_cached_cli_path", lambda: "/cache/copilot")

    mgr = AgentManager()
    assert not await mgr._start_client()
    assert not mgr.cli_outdated


_NOT_FOUND = (
    "CLI process exited with code 127\nstderr: GitHub Copilot CLI was not found. "
    "Run copilot in a terminal to install it"
)


@pytest.mark.parametrize(
    "error",
    [_NOT_FOUND, "CLI process exited with code 127", "stderr: GitHub Copilot CLI was not found."],
)
async def test_a_launcher_without_the_cli_is_reported_as_a_missing_cli(
    clients: list[str | None],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: str,
) -> None:
    """VS Code's launcher exits 127 without the CLI: offer the install (#690).

    It's explained in Settings, so it's logged without a traceback: an error
    report on every boot and retry told nobody anything new.
    """
    clients.append(error)
    monkeypatch.setattr(runtime, "sdk_cached_cli_path", lambda: None)

    mgr = AgentManager()
    with caplog.at_level("WARNING", logger=startup.logger.name):
        assert not await mgr._start_client()

    assert mgr.cli_missing
    assert not mgr.cli_outdated
    assert (mgr.start_error or "").startswith("the Copilot CLI is not installed")
    assert "install the Copilot CLI from Settings" in (mgr.start_error or "")
    [record] = caplog.records
    assert record.levelname == "WARNING"
    assert record.exc_info is None


@pytest.mark.parametrize(
    ("error", "cached"),
    [("CLI exploded", None), (_MISMATCH, "/cache/copilot"), (_NOT_FOUND, "/cache/copilot")],
)
async def test_an_unexplained_start_failure_keeps_its_traceback(
    clients: list[str | None],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: str,
    cached: str | None,
) -> None:
    """A known cause with no fix to offer (the SDK's own CLI failing) is still reported."""
    clients.append(error)
    monkeypatch.setattr(runtime, "sdk_cached_cli_path", lambda: cached)
    mgr = AgentManager()
    with caplog.at_level("WARNING", logger=startup.logger.name):
        assert not await mgr._start_client()

    [record] = caplog.records
    assert record.levelname == "ERROR"
    assert record.exc_info is not None
    assert not mgr.cli_missing


async def test_turns_report_the_start_error_not_the_probe(clients: list[str | None]) -> None:
    clients.append("CLI exploded")
    mgr = AgentManager()
    assert not await mgr._start_client()

    assert mgr.start_error == "the Copilot CLI failed to start (RuntimeError: CLI exploded)"
    with pytest.raises(RuntimeError, match="failed to start \\(RuntimeError: CLI exploded\\)"):
        mgr._require_ready()


async def test_a_failed_start_is_retried_after_the_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mgr = AgentManager()
    now = [1000.0]
    monkeypatch.setattr(startup.time, "monotonic", lambda: now[0])
    starts: list[bool] = []

    async def _start() -> None:
        starts.append(True)

    mgr.start = _start  # type: ignore[method-assign]
    mgr._starter.error = "RuntimeError: boot failed"
    mgr._starter._next_retry = now[0] + startup.RETRY_INTERVAL_SECONDS

    await mgr._ensure_runtime()
    assert starts == []

    now[0] += startup.RETRY_INTERVAL_SECONDS
    await mgr._ensure_runtime()
    assert starts == [True]


async def test_a_retried_start_does_not_rerun_the_boot_cleanup(
    clients: list[str | None], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The boot sweep interrupts ``running`` rows; on a retry those may be live."""
    mgr = AgentManager()
    boots: list[bool] = []

    async def _boot() -> None:
        boots.append(True)

    async def _enabled(_session: Any) -> bool:
        return True

    mgr._mark_interrupted_on_boot = _boot  # type: ignore[method-assign]
    monkeypatch.setattr(
        "precursor.backend.services.agents.manager.resolve_agents_enabled", _enabled
    )
    monkeypatch.setattr(runtime, "agents_available", lambda: (True, "ready"))
    clients.extend(["boot failed", "still failing"])

    await mgr.start()
    await mgr.start()

    assert boots == [True]
    assert not mgr.ready
    assert mgr._starter.error == "RuntimeError: still failing"


@pytest.mark.parametrize(
    ("error", "detail"),
    [(_MISMATCH, "is older than the SDK"), (_NOT_FOUND, "doesn't point at the Copilot CLI")],
)
async def test_a_failing_cli_path_override_asks_to_change_it_not_to_install(
    clients: list[str | None],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Any,
    error: str,
    detail: str,
) -> None:
    """``COPILOT_CLI_PATH`` wins over the SDK cache, so an install wouldn't help."""
    pinned = tmp_path / "copilot"
    pinned.write_text("#!/bin/sh\n")
    monkeypatch.setenv("COPILOT_CLI_PATH", str(pinned))
    monkeypatch.setattr(runtime, "sdk_cached_cli_path", lambda: None)
    clients.append(error)

    mgr = AgentManager()
    assert not await mgr._start_client()

    assert not mgr.cli_outdated
    assert not mgr.cli_missing
    assert detail in (mgr.start_error or "")
    assert "unset COPILOT_CLI_PATH" in (mgr.start_error or "")


async def test_concurrent_turns_share_one_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    """Turns arriving together while the runtime is down spawn one CLI, not one each."""
    mgr = AgentManager()
    starts: list[bool] = []
    release = asyncio.Event()

    async def _start() -> None:
        starts.append(True)
        await release.wait()
        mgr._starter._next_retry = startup.time.monotonic() + startup.RETRY_INTERVAL_SECONDS

    mgr.start = _start  # type: ignore[method-assign]
    turns = [asyncio.create_task(mgr._ensure_runtime()) for _ in range(3)]
    await asyncio.sleep(0)
    release.set()
    await asyncio.gather(*turns)

    assert starts == [True]


async def test_stopping_rearms_the_boot_sweep(monkeypatch: pytest.MonkeyPatch) -> None:
    """Disabling Agents leaves cut-off runs ``running``; re-enabling must sweep them."""
    mgr = AgentManager()
    boots: list[bool] = []

    async def _boot() -> None:
        boots.append(True)

    async def _enabled(_session: Any) -> bool:
        return True

    async def _started() -> bool:
        mgr._client = _Client(None)
        return True

    mgr._mark_interrupted_on_boot = _boot  # type: ignore[method-assign]
    mgr._start_client = _started  # type: ignore[method-assign]
    monkeypatch.setattr(
        "precursor.backend.services.agents.manager.resolve_agents_enabled", _enabled
    )
    monkeypatch.setattr(runtime, "agents_available", lambda: (True, "ready"))

    await mgr.start()
    await mgr.stop()
    await mgr.start()
    await mgr.stop()

    assert boots == [True, True]


def test_the_start_route_retries_in_process(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings' "Try again" starts the runtime without restarting Precursor."""
    from fastapi.testclient import TestClient

    from precursor.backend.main import create_app
    from precursor.backend.services.agents.manager import get_agent_manager

    calls: list[bool] = []

    async def _start() -> None:
        calls.append(True)

    with TestClient(create_app()) as client:
        monkeypatch.setattr(get_agent_manager(), "start", _start)
        body = client.post("/api/agents/runtime/start").json()

    assert calls == [True]
    assert "runtime_started" in body
    assert body["cli_missing"] is False

"""Starting the Copilot client, and recovering when it doesn't start.

An SDK upgrade pinned a CLI version that wasn't cached, so the probe fell back
to a ``copilot`` on ``PATH`` speaking an older protocol. The client failed at
boot, nothing retried it, and every turn failed with "Agents runtime not
available: ready (...)", quoting the probe instead of the real error.
"""

from __future__ import annotations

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


async def test_turns_report_the_start_error_not_the_probe(clients: list[str | None]) -> None:
    clients.append("CLI exploded")
    mgr = AgentManager()
    assert not await mgr._start_client()

    assert mgr.start_error == "RuntimeError: CLI exploded"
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
    assert mgr.start_error == "RuntimeError: still failing"

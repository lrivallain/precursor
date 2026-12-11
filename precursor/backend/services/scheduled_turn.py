"""A scheduled run takes its topic's turn, one turn at a time.

It waits while another turn runs in the topic, up to the run timeout; the run
is then skipped. The scheduler does that wait outside its workers
(``Scheduler._wait_left``), so a run waiting for its topic holds none. An open approval doesn't hold it back: its turn settles it, as
any new turn does, so a card nobody answers can't skip every run. Once the
topic is free the run holds it throughout, guards and built-in commands
included, so no other turn starts beside it; its model turn is the topic's
tracked turn, which Stop reaches.
"""

from __future__ import annotations

import anyio

from precursor.backend.services import turn_lifecycle
from precursor.backend.services.conversation_idle import wait_until_free
from precursor.backend.services.scheduled_commands import run_scheduled_prompt


class TopicBusy(Exception):
    """The topic stayed busy for the whole run timeout: the run never started."""


async def run_when_free(
    topic_id: int,
    prompt: str,
    *,
    timeout: float,
    wait: float | None = None,
    clear_context: bool = False,
    force: bool = False,
) -> None:
    """Run a scheduled prompt once its topic is free: it waits up to ``wait``
    seconds (``timeout`` by default), then runs within ``timeout``. A ``wait``
    of 0 means its wait is already over: skipped, however free the topic is.

    ``TopicBusy``: it never started. ``TimeoutError``: it started and ran out of
    time. ``turn_lifecycle.TurnStopped``: the user stopped its turn.
    """
    started = False
    try:
        if wait is not None and wait <= 0:
            raise TimeoutError
        # anyio's scopes, not asyncio.timeout: the turn's MCP clients use anyio task groups.
        with anyio.fail_after(timeout if wait is None else wait):
            while True:
                await wait_until_free("topic", topic_id, approvals_wait=False)
                if not turn_lifecycle.is_busy("topic", topic_id):
                    break  # no await between this check and the hold: it can't be taken
        with turn_lifecycle.reserved("topic", topic_id), anyio.fail_after(timeout):
            started = True
            await run_scheduled_prompt(topic_id, prompt, clear_context=clear_context, force=force)
    except TimeoutError:
        if started:
            raise
        raise TopicBusy(
            f"Skipped: another turn kept the topic busy for the whole run timeout ({timeout:g}s)."
        ) from None

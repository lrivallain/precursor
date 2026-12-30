"""Background ticker that wakes paused conversations up (``services/wakeups``).

Each due wakeup sends its prompt back into its conversation: a headless turn
for a topic or a chat (``services/turn``), a follow-up message for an agent. A
conversation still busy (a turn generating, an agent running or waiting on an
approval) keeps its wakeup until the next tick, so a wakeup never cuts into a
running turn.

A topic's or chat's wake message is stored, with a pending turn
(``durable_turns``), in the commit that consumes the wakeup: a stop before its
turn stores any reply runs it again after the restart; one cut mid-reply, or
already answered, is dropped.
"""

from __future__ import annotations

import asyncio
import contextlib
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.config import Settings
from precursor.backend.db import SessionLocal
from precursor.backend.models import AgentRun, AgentSession, PendingTurn, Wakeup
from precursor.backend.services import durable_turns, turn_lifecycle, wakeups
from precursor.backend.services.background_poll import BackgroundPoll
from precursor.backend.services.events import (
    broadcast_events,
    publish_wakeup_changed,
)

# Agent states a wakeup waits out. ``blocked`` is not one: the agent asked a
# question and stopped, and its own wakeup is a fine answer.
_AGENT_BUSY = frozenset({"pending", "running", "needs_approval"})
SOURCE = "wakeup"


class WakeupTicker(BackgroundPoll):
    task_name = "wakeup-ticker"
    label = "Wakeup ticker"
    poll_floor = 5

    def __init__(self, settings: Settings | None = None) -> None:
        super().__init__(settings)
        # Held so the turns a tick starts are not garbage-collected mid-run.
        self._turns: set[asyncio.Task[object]] = set()
        # A Wake now nudge can land during a periodic tick: one scan at a time,
        # so a due wakeup is consumed (and dispatched) exactly once.
        self._scan = asyncio.Lock()
        # The turns ``stop`` cancels: they stay owed, to run after the restart.
        self._cut_by_shutdown: set[asyncio.Task[object]] = set()
        # Pending turns whose turn ended, being cleared: not owed any more.
        self._settling: dict[tuple[str, int, int], asyncio.Task[object]] = {}

    @property
    def poll_seconds(self) -> int:
        return self._settings.wakeup_poll_seconds

    async def run_once(self) -> None:
        # Each conversation woken is held from its check to its turn's start.
        async with self._scan:
            with contextlib.ExitStack() as held:
                await self._recover(held)
                await self._scan_due(held)

    async def _recover(self, held: contextlib.ExitStack) -> None:
        """Run again the wake turns a stop left before any reply; drop the others."""
        woken: list[tuple[str, int, str, int]] = []
        async with SessionLocal() as session:
            for row in await durable_turns.owed(session, SOURCE):
                try:
                    # Busy: its turn runs here, or the user's does; try again later.
                    held.enter_context(turn_lifecycle.reserved(row.kind, row.container_id))  # type: ignore[arg-type]
                except turn_lifecycle.TurnBusy:
                    continue
                if not await self._still_owed(session, row):
                    continue
                outcome, message = await durable_turns.outcome(session, row)
                if outcome == "rerun" and message is not None:
                    woken.append((row.kind, row.container_id, message.content, message.id))
                else:
                    await durable_turns.drop(session, row=row)
            await session.commit()
        with broadcast_events():
            for kind, target_id, text, message_id in woken:
                self._wake(kind, target_id, text, message_id)

    async def _still_owed(self, session: AsyncSession, row: PendingTurn) -> bool:
        """Its turn may have run and ended (a Stop) while the rows before it were
        checked: owed only if it is neither being cleared nor gone."""
        if (row.kind, row.container_id, row.user_message_id) in self._settling:
            return False
        current = await session.execute(
            select(PendingTurn.id).where(
                PendingTurn.id == row.id, PendingTurn.message_public_id == row.message_public_id
            )
        )
        return current.scalar_one_or_none() is not None

    async def _scan_due(self, held: contextlib.ExitStack) -> None:
        from precursor.backend.services.satellites.hub import get_hub

        async with SessionLocal() as session:
            # A wakeup waiting for a satellite that is back is due now.
            await wakeups.wake_returned(session, get_hub().online)
            due = await wakeups.due(session)
            woken: list[tuple[str, int, str, int | None]] = []
            consumed = False
            for wakeup in due:
                verdict = await _verdict(session, wakeup, held)
                if verdict == "wait":
                    continue
                if verdict == "wake":
                    woken.append(await _stage(session, wakeup))
                await session.delete(wakeup)
                consumed = True
            if not consumed:
                return
            await session.commit()
        await publish_wakeup_changed()
        # The turns may start inside a Wake now request: untag them from its
        # window, or that window would drop their events as its own echoes.
        with broadcast_events():
            for kind, target_id, message, message_id in woken:
                if message_id is not None:
                    # Stored with the wakeup's consumption: show it now.
                    await durable_turns.announce(kind, target_id)  # type: ignore[arg-type]
                self._wake(kind, target_id, message, message_id)

    def _wake(self, kind: str, target_id: int, message: str, message_id: int | None) -> None:
        if kind == "agent":
            from precursor.backend.services.agents.manager import get_agent_manager

            manager = get_agent_manager()
            manager.enqueue(manager.send_message(target_id, message))
            return
        task = asyncio.create_task(
            self._turn(kind, target_id, message, message_id),
            name=f"wakeup-{kind}-{target_id}",
        )
        if message_id is not None:
            # On the task, not in the turn: a Stop can cancel it before it starts.
            # Registered before ``track``, so it is settling before the
            # conversation is free again.
            task.add_done_callback(lambda done: self._settle(done, kind, target_id, message_id))
        # Registered as the conversation's running turn, so Stop and clear-history
        # cancel it like any other; also kept here for shutdown.
        turn_lifecycle.track(kind, target_id, task)  # type: ignore[arg-type]
        self._turns.add(task)
        task.add_done_callback(self._turns.discard)

    async def _turn(self, kind: str, target_id: int, message: str, message_id: int | None) -> None:
        from precursor.backend.services.turn import run_container_turn

        await run_container_turn(
            kind,  # type: ignore[arg-type]
            target_id,
            message,
            message_kind=wakeups.MESSAGE_KIND_WAKEUP,
            user_message_id=message_id,
        )

    def _settle(
        self, done: asyncio.Task[object], kind: str, target_id: int, message_id: int
    ) -> None:
        """Ended, failed or stopped by the user: owed no more. Not when shutdown
        cut it, so the next start runs it again."""
        if done in self._cut_by_shutdown:
            self._cut_by_shutdown.discard(done)
            return
        key = (kind, target_id, message_id)
        task = asyncio.create_task(durable_turns.clear(kind, target_id, message_id))
        self._settling[key] = task
        task.add_done_callback(lambda _done: self._settling.pop(key, None))

    async def start(self) -> None:
        self._cut_by_shutdown.clear()
        await super().start()

    async def stop(self) -> None:
        """Stop polling, then cancel the turns still running: the MCP clients and
        agent services they use are closed right after."""
        await super().stop()
        # Only those still running: one that ended (a Stop) just before is settled.
        turns = [t for t in self._turns if not t.done()]
        # One the user's Stop is already cancelling is theirs: settled, not owed.
        self._cut_by_shutdown.update(t for t in turns if not t.cancelling())
        for task in turns:
            task.cancel()
        if turns:
            await asyncio.wait(turns, timeout=10)
        # Callbacks still queued for turns that ended just before, then their clears.
        await asyncio.sleep(0)
        settling = list(self._settling.values())
        if settling:
            await asyncio.wait(settling, timeout=10)


async def _verdict(
    session: AsyncSession, wakeup: Wakeup, held: contextlib.ExitStack
) -> Literal["wake", "wait", "drop"]:
    """Wake the conversation now, wait for it to be free, or drop a stale wakeup."""
    kind, target_id = wakeups.target_of(wakeup)
    if kind != "agent":
        try:
            held.enter_context(turn_lifecycle.reserved(kind, target_id))
        except turn_lifecycle.TurnBusy:
            return "wait"
        return "wake"
    from precursor.backend.services.agents.manager import get_agent_manager

    if not get_agent_manager().ready:
        return "wait"
    agent = await session.get(AgentSession, target_id)
    run = await session.get(AgentRun, wakeup.agent_run_id) if wakeup.agent_run_id else None
    if agent is None or run is None or agent.current_run_id != run.id:
        # Another execution took the agent over: the prompt belongs to the one
        # that paused, not to a history it never saw.
        return "drop"
    return "wait" if run.status in _AGENT_BUSY else "wake"


get_wakeup_ticker = WakeupTicker.instance


async def _stage(session: AsyncSession, wakeup: Wakeup) -> tuple[str, int, str, int | None]:
    """The turn a due wakeup sends; a topic's or chat's is stored with its pending turn."""
    from precursor.backend.services.satellites.hub import get_hub

    kind, target_id = wakeups.target_of(wakeup)
    back = get_hub().online(wakeup.satellite) if wakeup.satellite else None
    message = wakeups.wake_message(wakeup, back)
    if kind == "agent":
        return kind, target_id, message, None
    row = await durable_turns.stage(
        session,
        kind,
        target_id,
        message,
        message_kind=wakeups.MESSAGE_KIND_WAKEUP,
        source=SOURCE,
    )
    return kind, target_id, message, row.user_message_id

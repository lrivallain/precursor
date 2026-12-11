"""Background ticker of MCP sub-sessions (``services/sub_sessions``).

Each tick settles children whose run ended without reporting (an app restart
mid-turn), flags children waiting on an approval, delivers the notices of
parents now at rest, and starts queued children as run slots free up. The
immediate paths (a turn's end, the agent completion seam) do the same work as
it happens; the ticker is what makes it survive a busy parent or a restart.
"""

from __future__ import annotations

from sqlalchemy import select

from precursor.backend.db import SessionLocal
from precursor.backend.models import SubSession
from precursor.backend.services.background_poll import BackgroundPoll
from precursor.backend.services.sub_sessions import delivery, handback, queue, runner


class SubSessionTicker(BackgroundPoll):
    task_name = "sub-session-ticker"
    label = "Sub-session ticker"
    poll_floor = 5

    @property
    def poll_seconds(self) -> int:
        return 10

    async def run_once(self) -> None:
        for public_id, outcome in await queue.settle_orphans():
            await handback.child_rested(public_id, outcome)
        async with SessionLocal() as session:
            parents = await handback.flag_approvals(session)
            pending = await session.execute(
                select(SubSession.parent_public_id)
                # Reports sent to an agent the app stopped before it took them.
                .where(SubSession.handback_status.in_((*handback.DELIVERABLE, handback.SENT)))
                .distinct()
            )
            parents.update(p for p in pending.scalars() if p)
            # A delivery the app stopped in is recovered (``delivery.recover``).
            parents.update(await delivery.parents(session))
        for parent in sorted(parents):
            await handback.deliver(parent)
        await queue.start_queued()

    async def start(self) -> None:
        runner.resume()
        await super().start()

    async def stop(self) -> None:
        await super().stop()
        await runner.shutdown()


get_sub_session_ticker = SubSessionTicker.instance

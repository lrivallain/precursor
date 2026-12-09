"""Sub-session demo fixture: a parent chat and the three chats it spawned.

Imported by ``seed_demo.py`` for the screenshots, and runnable on its own to add
the fixture to a development database::

    UV_NO_SYNC=1 uv run --frozen python scripts/demo_sub_sessions.py

Re-running replaces the fixture. It refuses to touch the installed app's
database (the one under the user data directory).

Every ``sub_sessions`` row is seeded at rest (state ``done``, hand-back
``delivered``): a ``queued`` row would make the SubSessionTicker start a real
turn, and a ``started`` one with no live turn would be settled into a hand-back.
"""

from __future__ import annotations

import asyncio
import sys
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # the repo root

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.clock import utcnow
from precursor.backend.models import Chat, Message, MessageRole, SubSession
from precursor.backend.services.sub_sessions.common import MESSAGE_KIND_SUB_SESSION
from scripts.demo_side_chats import _ago, _chat_turn

PARENT_SLUG = "compare-ci-providers"

# (title, slug, brief, reply); the last one is shown running in the screenshot.
_CHILDREN = [
    (
        "GitHub Actions pricing",
        "github-actions-pricing",
        "Estimate GitHub Actions cost for our monorepo: ~1,200 CI runs a month, "
        "18 minutes each on 4-core Linux runners.",
        "About **$520/month**: 21,600 minutes on 4-core runners at $0.016/min, "
        "after the 3,000 included minutes.\n\n"
        "Caching node_modules and the uv venv would cut run time by roughly a third.",
    ),
    (
        "Buildkite agent costs",
        "buildkite-agent-costs",
        "Estimate Buildkite cost for the same load, with self-hosted agents on our "
        "existing Kubernetes cluster.",
        "About **$390/month**: $15 per active user for 22 users, plus ~$60 of extra "
        "node capacity.\n\nWe would own agent upgrades and autoscaling.",
    ),
    (
        "CircleCI migration effort",
        "circleci-migration-effort",
        "How much work would moving our 14 workflows to CircleCI be?",
        "Going through the workflows: 9 map one to one onto CircleCI jobs so far; "
        "checking the matrix builds next…",
    ),
]


async def _clear(s: AsyncSession) -> None:
    slugs = [PARENT_SLUG, *(c[1] for c in _CHILDREN)]
    chats = list((await s.execute(select(Chat).where(Chat.slug.in_(slugs)))).scalars())
    if not chats:
        return
    ids = [c.public_id for c in chats]
    await s.execute(delete(SubSession).where(SubSession.child_public_id.in_(ids)))
    await s.execute(delete(Message).where(Message.chat_id.in_([c.id for c in chats])))
    await s.execute(delete(Chat).where(Chat.id.in_([c.id for c in chats])))
    await s.flush()


def _report(children: list[tuple[Chat, str]]) -> str:
    """The hand-back notice, in the format of ``handback._notice`` / ``_line``."""
    lines = [
        f"- **{chat.title}** (chat, conversation_id `{chat.public_id}`) finished (idle):"
        "\n\n  " + "\n\n  ".join(reply.splitlines())
        for chat, reply in children
    ]
    head = "↩ Sub-sessions report back (automatic message, not from the user):"
    return head + "\n\n" + "\n".join(lines)


async def seed_sub_sessions(s: AsyncSession) -> Chat:
    """Add (or replace) the fixture. Doesn't commit."""
    now = utcnow()
    await _clear(s)
    parent = Chat(
        title="Compare CI providers",
        slug=PARENT_SLUG,
        created_at=_ago(now, hours=1),
        last_read_at=now,
    )
    s.add(parent)
    await s.flush()
    await _chat_turn(
        s,
        parent,
        "Compare GitHub Actions, Buildkite and CircleCI for the monorepo: cost and "
        "migration effort. Research each one in parallel.",
        "I started three sub-sessions, one per provider. I'll compare them as they report back.",
        _ago(now, minutes=50),
    )

    children: list[Chat] = []
    for i, (title, slug, brief, reply) in enumerate(_CHILDREN):
        child = Chat(title=title, slug=slug, created_at=_ago(now, minutes=49 - i), last_read_at=now)
        s.add(child)
        await s.flush()
        await _chat_turn(s, child, brief, reply, _ago(now, minutes=49 - i))
        children.append(child)
        s.add(
            SubSession(
                child_public_id=child.public_id,
                child_kind="chat",
                parent_public_id=parent.public_id,
                parent_kind="chat",
                root_public_id=parent.public_id,
                depth=1,
                notify_parent=True,
                state="done",
                outcome="idle",
                handback_status="delivered",
                finished_at=_ago(now, minutes=30 - i),
                created_at=_ago(now, minutes=49 - i),
            )
        )

    at = _ago(now, minutes=28)
    finished = [(c, _CHILDREN[i][3]) for i, c in enumerate(children[:2])]
    s.add(
        Message(
            chat_id=parent.id,
            role=MessageRole.USER,
            kind=MESSAGE_KIND_SUB_SESSION,
            content=_report(finished),
            created_at=at,
        )
    )
    s.add(
        Message(
            chat_id=parent.id,
            role=MessageRole.ASSISTANT,
            content="Two of three are in:\n\n"
            "| Provider | Monthly cost | Ops burden |\n|---|---|---|\n"
            "| GitHub Actions | ~$520 | none |\n"
            "| Buildkite | ~$390 | agent upgrades, autoscaling |\n\n"
            "Buildkite is cheaper but we'd run the agents ourselves. "
            "I'm still waiting on the CircleCI migration estimate before recommending one.",
            prompt_tokens=2100,
            completion_tokens=160,
            model="mock",
            created_at=at + timedelta(seconds=7),
        )
    )
    await s.flush()
    return parent


async def _main() -> None:
    from precursor.backend import config, db

    url = config.get_settings().database_url
    if config.user_data_dir().as_posix() in url:
        raise SystemExit(f"Not seeding the installed app's database: {url}")
    await db.init_db()
    async with db.SessionLocal() as s:
        parent = await seed_sub_sessions(s)
        await s.commit()
    print(f"Seeded the sub-session demo ({PARENT_SLUG}, chat {parent.id}) into {url}")


if __name__ == "__main__":
    asyncio.run(_main())

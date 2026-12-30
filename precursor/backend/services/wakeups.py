"""Self wakeups: a model pauses its conversation and wakes it up later.

A model waiting on something outside the conversation (a CI run, a deploy, a
long job) calls ``schedule_wakeup`` and ends its turn. The conversation is then
"paused" until ``wake_at``, when the ticker (``services/wakeup_ticker``) sends
the model's own prompt back in as a new turn. Topics and chats get the tools as
built-in tools of the turn (``services/wakeup_tools``); agents get them from the
Precursor MCP server, keyed by their id.

Everything here is keyed by a ``(kind, target_id)`` pair, kind being
``"topic"``, ``"chat"`` or ``"agent"``.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from precursor.backend.clock import utcnow
from precursor.backend.db import SessionLocal
from precursor.backend.models import AgentRun, AgentSession, Chat, Topic, Wakeup
from precursor.backend.schemas.wakeup import WakeupKind, WakeupRead
from precursor.backend.services.events import publish_wakeup_changed

#: ``Message.kind`` of the user turn a wakeup sends.
MESSAGE_KIND_WAKEUP = "wakeup"
MIN_DELAY = timedelta(seconds=10)
MAX_DELAY = timedelta(days=30)
MAX_PROMPT_CHARS = 8000

_MODELS: dict[WakeupKind, Any] = {"topic": Topic, "chat": Chat, "agent": AgentSession}


class WakeupError(ValueError):
    """A wakeup request was refused; the message is safe to show the model."""


def _column(kind: WakeupKind) -> InstrumentedAttribute[int | None]:
    return {
        "topic": Wakeup.topic_id,
        "chat": Wakeup.chat_id,
        "agent": Wakeup.agent_session_id,
    }[kind]


def target_of(wakeup: Wakeup) -> tuple[WakeupKind, int]:
    if wakeup.topic_id is not None:
        return "topic", wakeup.topic_id
    if wakeup.chat_id is not None:
        return "chat", wakeup.chat_id
    assert wakeup.agent_session_id is not None
    return "agent", wakeup.agent_session_id


def _aware(value: datetime) -> datetime:
    """SQLite hands timestamps back naive; they are stored UTC."""
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _parse_at(value: str) -> datetime:
    """ISO 8601, a trailing ``Z`` allowed; a naive time is taken as UTC."""
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = f"{text[:-1]}+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise WakeupError(f"`at` is not an ISO 8601 date-time: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def resolve_wake_at(
    *, delay_seconds: float | None, at: str | None, now: datetime | None = None
) -> datetime:
    """When to wake up, from exactly one of a delay or an absolute time."""
    now = now or utcnow()
    if (delay_seconds is None) == (at is None or not at.strip()):
        raise WakeupError("Give exactly one of `delay_seconds` or `at`.")
    wake_at = now + timedelta(seconds=delay_seconds) if delay_seconds is not None else None
    wake_at = wake_at or _parse_at(at or "")
    if wake_at - now < MIN_DELAY:
        raise WakeupError(f"A wakeup must be at least {int(MIN_DELAY.total_seconds())}s away.")
    if wake_at - now > MAX_DELAY:
        raise WakeupError(f"A wakeup can be at most {MAX_DELAY.days} days away.")
    return wake_at


async def get_wakeup(session: AsyncSession, kind: WakeupKind, target_id: int) -> Wakeup | None:
    result = await session.execute(select(Wakeup).where(_column(kind) == target_id))
    return result.scalar_one_or_none()


async def is_paused(kind: WakeupKind, target_id: int) -> bool:
    """Whether a conversation holds a pending wakeup (opens its own session)."""
    async with SessionLocal() as session:
        return await get_wakeup(session, kind, target_id) is not None


async def schedule(
    session: AsyncSession,
    kind: WakeupKind,
    target_id: int,
    *,
    wake_at: datetime,
    prompt: str,
    reason: str | None = None,
    satellite: str | None = None,
) -> Wakeup:
    """Pause a conversation until ``wake_at``, replacing any wakeup it had.

    With ``satellite``, it wakes up as soon as that satellite is connected,
    and at ``wake_at`` at the latest.
    """
    prompt = prompt.strip()
    if not prompt:
        raise WakeupError("`prompt` must not be empty: it is what you will be woken up with.")
    if len(prompt) > MAX_PROMPT_CHARS:
        raise WakeupError(f"`prompt` is limited to {MAX_PROMPT_CHARS} characters.")
    target = await session.get(_MODELS[kind], target_id)
    if target is None:
        raise WakeupError(f"No {kind} with id {target_id}.")
    satellite = await _paired_satellite(session, satellite)
    run_id = await _pausable_run(session, target) if kind == "agent" else None
    wakeup = await get_wakeup(session, kind, target_id)
    if wakeup is None:
        wakeup = Wakeup(**{_column(kind).key: target_id})
        session.add(wakeup)
    wakeup.agent_run_id = run_id
    wakeup.wake_at = wake_at
    wakeup.prompt = prompt
    wakeup.reason = (reason or "").strip() or None
    wakeup.satellite = satellite
    await session.commit()
    await session.refresh(wakeup)
    await publish_wakeup_changed()
    return wakeup


async def _paired_satellite(session: AsyncSession, name: str | None) -> str | None:
    """``name`` if it is a paired satellite; read from the database, so it holds
    in the stdio server agents reach these tools through too."""
    name = (name or "").strip()
    if not name:
        return None
    from precursor.backend.services.remote_access import sessions as remote_sessions

    paired = remote_sessions.satellite_names(await remote_sessions.load(session))
    if name not in paired:
        known = ", ".join(sorted(paired)) or "none"
        raise WakeupError(f"No satellite named {name!r} (paired satellites: {known}).")
    return name


async def wake_returned(session: AsyncSession, online: Callable[[str], bool]) -> int:
    """Make due the wakeups waiting for a satellite that is now connected."""
    waiting = await session.execute(
        select(Wakeup.satellite)
        .where(Wakeup.satellite.is_not(None), Wakeup.wake_at > utcnow())
        .distinct()
    )
    back = [name for name in waiting.scalars().all() if name and online(name)]
    if not back:
        return 0
    result = await session.execute(
        update(Wakeup)
        .where(Wakeup.satellite.in_(back), Wakeup.wake_at > utcnow())
        .values(wake_at=utcnow())
        # Not evaluated in Python: SQLite hands back naive times to compare.
        .execution_options(synchronize_session=False)
    )
    await session.commit()
    await publish_wakeup_changed()
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


async def _pausable_run(session: AsyncSession, agent: AgentSession) -> int:
    """The agent execution a wakeup will resume: its current one, if it may pause."""
    run = await session.get(AgentRun, agent.current_run_id) if agent.current_run_id else None
    if run is None:
        raise WakeupError("This agent has no execution to pause.")
    if run.workflow_run_id is not None:
        # A workflow reads a resting step as finished and would start the next one.
        raise WakeupError(
            "A workflow step can't pause itself: finish the step, or report that it is blocked."
        )
    return int(run.id)


async def cancel(session: AsyncSession, kind: WakeupKind, target_id: int) -> bool:
    """Drop a conversation's wakeup; True when it had one."""
    result = await session.execute(delete(Wakeup).where(_column(kind) == target_id))
    await session.commit()
    if not result.rowcount:  # type: ignore[attr-defined]
        return False
    await publish_wakeup_changed()
    return True


async def wake_now(session: AsyncSession, wakeup: Wakeup) -> None:
    """Make a wakeup due, so the next tick wakes the conversation up."""
    wakeup.wake_at = utcnow()
    await session.commit()
    await publish_wakeup_changed()


async def due(session: AsyncSession) -> list[Wakeup]:
    result = await session.execute(
        select(Wakeup).where(Wakeup.wake_at <= utcnow()).order_by(Wakeup.wake_at)
    )
    return list(result.scalars().all())


async def list_pending(session: AsyncSession) -> list[WakeupRead]:
    """Every paused conversation, soonest wakeup first, with its title."""
    rows = (await session.execute(select(Wakeup).order_by(Wakeup.wake_at))).scalars().all()
    items: list[WakeupRead] = []
    for wakeup in rows:
        kind, target_id = target_of(wakeup)
        target = await session.get(_MODELS[kind], target_id)
        items.append(
            WakeupRead(
                id=wakeup.id,
                kind=kind,
                target_id=target_id,
                title=getattr(target, "title", None) or "",
                wake_at=wakeup.wake_at,
                prompt=wakeup.prompt,
                reason=wakeup.reason,
                satellite=wakeup.satellite,
                created_at=wakeup.created_at,
            )
        )
    return items


async def resolve_public_id(session: AsyncSession, public_id: str) -> tuple[WakeupKind, int] | None:
    """The conversation (topic, chat or agent) a public id names."""
    kind: WakeupKind
    for kind in ("agent", "topic", "chat"):
        model = _MODELS[kind]
        row = await session.execute(select(model.id).where(model.public_id == public_id.strip()))
        found = row.scalar_one_or_none()
        if found is not None:
            return kind, found
    return None


def wake_message(wakeup: Wakeup, satellite_online: bool | None = None) -> str:
    """The user turn a wakeup sends: marked, so nobody mistakes it for the user.

    A wakeup waiting for a satellite says whether it is back or the wait ran out.
    """
    paused = _aware(wakeup.updated_at).strftime("%Y-%m-%d %H:%M UTC")
    head = f"⏰ Self wake-up (scheduled at {paused})"
    if wakeup.satellite:
        name = wakeup.satellite
        # Not "the wait ran out": a Wake now, or a reconnect followed by a drop
        # while the conversation was busy, wakes it before its time too.
        why = (
            f"satellite '{name}' is back"
            if satellite_online
            else f"satellite '{name}' is still offline"
        )
        head = f"{head}, {why}"
    return f"{head}: {wakeup.prompt}"


def as_dict(wakeup: Wakeup) -> dict[str, Any]:
    """What a tool returns about a scheduled wakeup."""
    kind, target_id = target_of(wakeup)
    return {
        "scheduled": True,
        "kind": kind,
        "target_id": target_id,
        "wake_at": _aware(wakeup.wake_at).isoformat(),
        "now": utcnow().isoformat(),
        "prompt": wakeup.prompt,
        "reason": wakeup.reason,
        "satellite": wakeup.satellite,
        "note": "The conversation is paused. End your turn now; you will be woken up "
        "with the prompt above"
        + (f" as soon as '{wakeup.satellite}' is back." if wakeup.satellite else "."),
    }

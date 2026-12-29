"""Remote access state: the on/off switch and the paired devices' sessions.

Stored as one JSON ``AppSetting`` row. Only a SHA-256 of each session token is
kept, so a copy of the database doesn't let anyone in.
"""

from __future__ import annotations

import hashlib
import json
import secrets
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.clock import utcnow
from precursor.backend.models import AppSetting
from precursor.backend.services.loop_lock import LoopLock
from precursor.backend.services.setting_rows import store_setting

SETTING_KEY = "remote_access"
SESSION_TTL = timedelta(days=30)
# Sliding expiry: `last_used` is written back at most this often, so a phone
# streaming events doesn't turn every request into a database write.
TOUCH_EVERY = timedelta(hours=1)
MAX_SESSIONS = 10
DEVICE = "device"
SATELLITE = "satellite"
_LABEL_MAX = 120


@dataclass
class RemoteSession:
    id: str
    token_hash: str
    label: str
    created_at: str
    last_used_at: str
    # A phone or browser ("device"), or a satellite lending its tools
    # (ADR-0003), whose label is its name and stays fixed.
    kind: str = DEVICE

    @property
    def is_satellite(self) -> bool:
        return self.kind == SATELLITE

    def expired(self, now: datetime) -> bool:
        return now - datetime.fromisoformat(self.last_used_at) > SESSION_TTL


@dataclass
class RemoteAccessState:
    enabled: bool = False
    sessions: list[RemoteSession] = field(default_factory=list)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _parse(raw: object) -> RemoteAccessState:
    if not isinstance(raw, dict):
        return RemoteAccessState()
    sessions = []
    for item in raw.get("sessions") or []:
        try:
            sessions.append(RemoteSession(**item))
        except TypeError:
            continue  # a malformed entry is dropped, not fatal
    return RemoteAccessState(enabled=raw.get("enabled") is True, sessions=sessions)


async def load(session: AsyncSession) -> RemoteAccessState:
    row = await session.get(AppSetting, SETTING_KEY)
    if row is None:
        return RemoteAccessState()
    try:
        return _parse(json.loads(row.value))
    except json.JSONDecodeError:
        return RemoteAccessState()


def _row(entry: RemoteSession) -> dict[str, str]:
    # A device row stays as it was before satellites, so an older build can still read it.
    row = asdict(entry)
    if entry.kind == DEVICE:
        del row["kind"]
    return row


async def _save(session: AsyncSession, state: RemoteAccessState) -> None:
    """Persist ``state``, dropping expired sessions; the caller commits."""
    now = utcnow()
    state.sessions = [s for s in state.sessions if not s.expired(now)]
    payload = {"enabled": state.enabled, "sessions": [_row(s) for s in state.sessions]}
    await store_setting(session, SETTING_KEY, payload)


_DEVICES = (
    ("iPhone", "iPhone"),
    ("iPad", "iPad"),
    ("Android", "Android"),
    ("Macintosh", "Mac"),
    ("Windows", "Windows"),
    ("Linux", "Linux"),
)
# Order matters: Edge and Chrome on iOS also say "Safari"; Edge also says "Chrome".
_BROWSERS = (
    ("EdgiOS", "Edge"),
    ("EdgA", "Edge"),
    ("Edg/", "Edge"),
    ("CriOS", "Chrome"),
    ("FxiOS", "Firefox"),
    ("Firefox", "Firefox"),
    ("Chrome", "Chrome"),
    ("Safari", "Safari"),
)


def device_label(user_agent: str) -> str:
    """A readable default name for a paired device ("iPhone · Safari"), from its user agent."""
    device = next((name for token, name in _DEVICES if token in user_agent), "")
    browser = next((name for token, name in _BROWSERS if token in user_agent), "")
    return " · ".join(part for part in (device, browser) if part) or clean_label(user_agent)


def clean_label(label: str) -> str:
    """A device name as stored: printable, trimmed, at most 120 characters."""
    return "".join(ch for ch in label if ch.isprintable()).strip()[:_LABEL_MAX]


def rename(state: RemoteAccessState, session_id: str, label: str) -> RemoteSession | None:
    """Give a paired device a name; ``None`` when there is no such device."""
    cleaned = clean_label(label)
    for entry in state.sessions:
        if entry.id == session_id and not entry.is_satellite:
            if cleaned:
                entry.label = cleaned
            return entry
    return None


def satellite_names(state: RemoteAccessState) -> list[str]:
    return [s.label for s in state.sessions if s.is_satellite]


def replace_satellite(state: RemoteAccessState, name: str) -> str:
    """Pair satellite ``name`` again: drop its old session, issue a new one."""
    state.sessions = [s for s in state.sessions if not (s.is_satellite and s.label == name)]
    return issue(state, name, SATELLITE)


def issue(state: RemoteAccessState, label: str, kind: str = DEVICE) -> str:
    """Add a session to ``state`` and return its token (shown once, never stored)."""
    now = utcnow().isoformat()
    token = secrets.token_urlsafe(32)
    cleaned = clean_label(label)
    state.sessions.append(
        RemoteSession(
            id=secrets.token_hex(8),
            token_hash=hash_token(token),
            label=cleaned or "Unknown device",
            created_at=now,
            last_used_at=now,
            kind=kind,
        )
    )
    # Oldest first: past the cap, the least recently created device goes.
    # Devices and satellites are capped apart, so a phone never evicts a satellite.
    kept = {
        id(s)
        for group in (
            [s for s in state.sessions if not s.is_satellite],
            [s for s in state.sessions if s.is_satellite],
        )
        for s in group[-MAX_SESSIONS:]
    }
    state.sessions = [s for s in state.sessions if id(s) in kept]
    return token


def find(state: RemoteAccessState, token: str | None) -> RemoteSession | None:
    """The live session ``token`` belongs to, if any."""
    if not token:
        return None
    wanted = hash_token(token)
    now = utcnow()
    for entry in state.sessions:
        if secrets.compare_digest(entry.token_hash, wanted) and not entry.expired(now):
            return entry
    return None


# When each device was last seen, to the request, while this process runs.
# The stored `last_used_at` is only written back hourly (TOUCH_EVERY); this
# tells a device in use right now from one gone for an hour, without a
# database write per request.
_seen: dict[str, datetime] = {}


def mark_seen(entry: RemoteSession) -> None:
    _seen[entry.id] = utcnow()


def last_seen(entry: RemoteSession) -> datetime:
    """The latest request from the device that this process knows of."""
    stored = datetime.fromisoformat(entry.last_used_at)
    seen = _seen.get(entry.id)
    return max(stored, seen) if seen is not None else stored


def needs_touch(entry: RemoteSession) -> bool:
    return utcnow() - datetime.fromisoformat(entry.last_used_at) > TOUCH_EVERY


def revoke(state: RemoteAccessState, session_id: str | None = None) -> bool:
    """Drop one session (or all of them with ``None``); whether anything went."""
    before = len(state.sessions)
    state.sessions = [] if session_id is None else [s for s in state.sessions if s.id != session_id]
    kept = {s.id for s in state.sessions}
    for gone in [key for key in _seen if key not in kept]:
        del _seen[gone]
    return len(state.sessions) != before


# One writer at a time: every change is a read-modify-write of the whole row,
# so two interleaved writers would undo each other (a revoked device coming
# back, a new pairing lost).
_lock = LoopLock()


# Bumped on every change, so a long-lived response (the event stream) knows
# when to check its device is still allowed.
_generation = 0


def generation() -> int:
    return _generation


async def update[T](mutate: Callable[[RemoteAccessState], T]) -> tuple[RemoteAccessState, T]:
    """Load, change and commit the state as one serialized step.

    ``mutate`` changes the state it is given in place and returns a result.
    Uses its own database session so the commit can't be mixed with a request's.
    """
    from precursor.backend.db import SessionLocal

    async with _lock, SessionLocal() as db:
        state = await load(db)
        result = mutate(state)
        await _save(db, state)
        await db.commit()
    global _generation
    _generation += 1
    return state, result


def touch(state: RemoteAccessState, token: str | None) -> RemoteSession | None:
    """Mark the session ``token`` as used now; ``None`` if it is gone."""
    entry = find(state, token)
    if entry is not None:
        entry.last_used_at = utcnow().isoformat()
    return entry

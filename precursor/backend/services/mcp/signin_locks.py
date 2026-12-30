"""Single-flight browser sign-ins: one at a time per credential, and per fixed port.

Two triggers must not open competing browser flows fighting over one loopback
redirect port. Locks are keyed by *auth family* (servers sharing a token, like
the Agent 365 servers, share a sign-in, so the second never re-opens a browser
for a credential the first just got), except for profiles bound to one fixed
port with no fallback (user servers): those share the port's lock, since two of
them can't wait on the same loopback at once.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from precursor.backend.services.mcp.oauth_profile import OAuthProfile

_locks: dict[str, asyncio.Lock] = {}

# Which sign-in holds each lock: on a shared port, another credential's, which
# is the one a click must take over (and name).
lock_holders: dict[str, OAuthProfile] = {}


def lock_key(profile: OAuthProfile) -> str:
    return profile.auth_family if profile.port_fallback else f"port:{profile.redirect_port}"


def lock_for(profile: OAuthProfile) -> asyncio.Lock:
    """The single-flight sign-in lock for ``profile``, created on first use."""
    key = lock_key(profile)
    lock = _locks.get(key)
    if lock is None:
        lock = asyncio.Lock()
        _locks[key] = lock
    return lock


async def wait_lock_free(lock: asyncio.Lock) -> None:
    """Block until ``lock``'s current holder releases it.

    :class:`asyncio.Lock` exposes no "wait until free" primitive, so we queue on
    it and let go the instant we win it — the caller then re-acquires it for the
    actual critical section. Used to take over a lock after signalling a stale
    in-flight sign-in to abort.
    """
    await lock.acquire()
    lock.release()

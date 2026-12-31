"""Which sign-in each user OAuth server uses: its own, or one it shares.

One sign-in can serve several servers: Google's Gmail, Drive and Calendar
servers take tokens from the same client at ``accounts.google.com``. Servers
sharing a sign-in store one set of tokens, ask for the union of their scopes,
and raise one prompt between them.

A server shares a sign-in when:

* its **"same sign-in as"** setting names another server: it then signs in as
  that server does (its client, authorization server and tokens);
* or, left automatic, it has the **same client ID and the same entered
  authorization server** as another server. Both must be entered: the
  authorization server pins where the tokens come from, so a token is never
  handed to a server whose sign-in would have gone elsewhere. A client ID alone
  is not enough, since the same string may name a client of another provider.

``own`` keeps a server's sign-in to itself, as does a client the server
registered (no client ID entered), which belongs to that server alone.

:func:`reconcile` runs in the transaction that changes the servers: it moves a
server's own tokens onto the shared sign-in it joins (if that one has none yet)
and deletes the stored sign-ins no server uses any more. :func:`install` then
registers the new profiles and gives the servers whose profile changed a fresh
provider.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass, replace

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend.db import SessionLocal
from precursor.backend.models import AppSetting, MCPServer
from precursor.backend.services.loop_lock import LoopLock
from precursor.backend.services.mcp import user_oauth
from precursor.backend.services.mcp.oauth_profile import OAuthProfile

OWN = "own"


def credential_target(value: str | None) -> int | None:
    """The server id a stored ``oauth_credential`` points at, if any."""
    return int(value) if value and value.isdigit() else None


def encode_credential(value: str | int | None) -> str | None:
    """The stored form of an API ``oauth_credential`` ("auto", "own" or an id)."""
    if value is None or value == "auto":
        return None
    return OWN if value == OWN else str(int(value))


def decode_credential(stored: str | None) -> str | int:
    """The API form of a stored ``oauth_credential``."""
    target = credential_target(stored)
    return target if target is not None else (OWN if stored == OWN else "auto")


def can_be_followed(row: MCPServer) -> bool:
    """Whether another server may use ``row``'s sign-in ("same sign-in as").

    It must sign in with OAuth on its own (no chains) and have its authorization
    server entered: a follower discovers from its own URL, so only a pinned
    server keeps the tokens and client of ``row`` going where ``row``'s go.
    """
    return (
        user_oauth.profile_from_row(row) is not None
        and bool(row.oauth_authorization_server)
        and credential_target(row.oauth_credential) is None
    )


async def check_target(session: AsyncSession, row: MCPServer) -> str | None:
    """Why ``row``'s "same sign-in as" can't be followed, or ``None`` if it can."""
    target_id = credential_target(row.oauth_credential)
    if target_id is None:
        return None
    if target_id == row.id:
        return "a server can't share its own sign-in"
    with session.no_autoflush:  # the edit is checked before it is written
        target = await session.get(MCPServer, target_id)
    if target is None or not can_be_followed(target):
        return (
            "the server to share a sign-in with must exist, sign in with OAuth with its "
            "authorization server entered, and not share another server's sign-in"
        )
    return None


async def share_secret(
    session: AsyncSession, row: MCPServer, *, only_missing: bool = False
) -> None:
    """Give ``row``'s client secret to the other servers on its automatic sign-in.

    One sign-in, one client, one secret: a secret entered (or cleared) on one
    member holds for the group, so a rotation is never shadowed by a sibling's
    old copy. ``only_missing``: just to those without one, for a member about to
    be deleted, so the others can still renew. Runs in the caller's transaction.
    """
    if not row.oauth_client_id or credential_target(row.oauth_credential) is not None:
        return
    await session.flush()
    rows = (await session.execute(select(MCPServer))).scalars().all()
    profiles = resolve(rows)
    mine = profiles.get(row.name)
    if mine is None:
        return
    for other in rows:
        theirs = profiles.get(other.name)
        if other.id == row.id or theirs is None or theirs.tokens_key != mine.tokens_key:
            continue
        if credential_target(other.oauth_credential) is not None:
            continue  # a follower: its own client fields aren't used
        if other.oauth_client_id == row.oauth_client_id and not (
            only_missing and other.oauth_client_secret
        ):
            other.oauth_client_secret = row.oauth_client_secret


async def unlink_followers(session: AsyncSession, server_id: int) -> None:
    """Point the servers sharing ``server_id``'s sign-in back at automatic.

    Before it goes: an id SQLite hands out again must not pick them up.
    """
    await session.execute(
        update(MCPServer)
        .where(MCPServer.oauth_credential == str(server_id))
        .values(oauth_credential=None)
    )


def _shared_keys(client_id: str, authorization_server: str) -> tuple[str, str, str, str]:
    identity = f"{authorization_server.rstrip('/')}\n{client_id}"
    base = f"{user_oauth.KEY_PREFIX}shared:{hashlib.sha256(identity.encode()).hexdigest()[:16]}"
    return f"{base}:tokens", f"{base}:issued_at", f"{base}:login_hint", f"{base}:issuer"


def _source(row: MCPServer, rows: dict[int, MCPServer], own: dict[int, OAuthProfile]) -> MCPServer:
    """The server whose sign-in ``row`` uses, following "same sign-in as" links."""
    target = credential_target(row.oauth_credential)
    if target is None or target == row.id or target not in own:
        return row
    # A link the API would refuse now (see can_be_followed) is ignored.
    return rows[target] if can_be_followed(rows[target]) else row


def _group_profile(source: MCPServer, profile: OAuthProfile) -> OAuthProfile:
    """``source``'s profile with the keys of the sign-in it shares, if any."""
    entered = source.oauth_authorization_server
    if source.oauth_credential == OWN or profile.registers_client or not entered:
        return profile
    tokens, issued_at, login_hint, issuer = _shared_keys(profile.client_id, entered)
    return replace(
        profile, tokens_key=tokens, issued_at_key=issued_at, login_hint_key=login_hint,
        issuer_key=issuer,
    )  # fmt: skip


def _union_scopes(profiles: Iterable[OAuthProfile]) -> str | None:
    scopes = [scope for p in profiles for scope in (p.scopes or "").split()]
    return " ".join(dict.fromkeys(scopes)) or None


def resolve(rows: Iterable[MCPServer]) -> dict[str, OAuthProfile]:
    """Every OAuth server's profile, by name, with the sign-in it shares."""
    by_id = {row.id: row for row in rows}
    own = {
        row.id: profile
        for row in by_id.values()
        if (profile := user_oauth.profile_from_row(row)) is not None
    }
    groups: dict[str, list[tuple[MCPServer, MCPServer]]] = {}
    for row_id in sorted(own):
        source = _source(by_id[row_id], by_id, own)
        key = _group_profile(source, own[source.id]).tokens_key
        groups.setdefault(key, []).append((by_id[row_id], source))
    out: dict[str, OAuthProfile] = {}
    for members in groups.values():
        anchor = min((source for _row, source in members), key=lambda r: r.id)
        secrets = [own[s.id].client_secret for _r, s in sorted(members, key=lambda m: m[1].id)]
        shared = replace(
            _group_profile(anchor, own[anchor.id]),
            client_secret=next(filter(None, secrets), None),
            scopes=_union_scopes(own[row.id] for row, _src in members),
        )
        for row, _src in members:
            out[row.name] = replace(shared, server=row.name, label=row.name, url=own[row.id].url)
    return out


@dataclass(frozen=True, slots=True)
class Plan:
    """What a change did to the servers' sign-ins.

    ``changed``: servers whose profile changed (a fresh provider). ``rekeyed``:
    those now on another sign-in, or signing in differently (another secret,
    other parameters): their session goes too. ``grown``: those whose
    scopes grew, so their stored tokens may lack some.
    """

    changed: frozenset[str]
    rekeyed: frozenset[str]
    grown: frozenset[str]


# User-server changes, one at a time: each reconciles against the sign-ins the
# previous one left, and installs what the database now holds.
changes = LoopLock()


def _keys(profile: OAuthProfile) -> list[str]:
    keys = [profile.tokens_key, profile.issued_at_key, profile.login_hint_key]
    return keys + [key for key in (profile.issuer_key, profile.client_key) if key]


async def _put(session: AsyncSession, key: str, value: str) -> None:
    row = await session.get(AppSetting, key)
    if row is None:
        session.add(AppSetting(key=key, value=value))
    else:
        row.value = value


async def _adopt_own_sign_in(session: AsyncSession, row: MCPServer, profile: OAuthProfile) -> bool:
    """Move ``row``'s own tokens onto the shared sign-in it joins, if that has none.

    Returns whether it did. The caller adopts once per shared sign-in.
    """
    own = user_oauth.profile_from_row(row)
    if own is None or own.tokens_key == profile.tokens_key:
        return False
    # Only tokens of the very client and authorization server the sign-in is for.
    same = (own.client_id, own.authorization_server) == (
        profile.client_id,
        profile.authorization_server,
    )
    if not same or not own.client_id:
        return False
    if await session.get(AppSetting, profile.tokens_key) is not None:
        return False
    if (await session.get(AppSetting, own.tokens_key)) is None:
        return False
    for old_key, new_key in zip(_keys(own)[:4], _keys(profile)[:4], strict=False):
        if old_key and new_key and (old := await session.get(AppSetting, old_key)) is not None:
            await _put(session, new_key, old.value)
            await session.delete(old)
    await session.flush()
    return True


def _how_it_signs_in(profile: OAuthProfile) -> OAuthProfile:
    """``profile`` without what a warm session can keep across a change: the
    scopes (asked for at the next sign-in) and the server's own name and URL."""
    return replace(profile, scopes=None, url="", server="", label="")


def _scopes(profile: OAuthProfile | None) -> set[str]:
    return set((profile.scopes or "").split()) if profile is not None else set()


async def reconcile(session: AsyncSession, before: dict[str, OAuthProfile]) -> Plan:
    """Adopt and forget stored sign-ins for the servers as ``session`` now has them.

    ``before`` are the profiles registered until now. Runs in the caller's
    transaction, so it commits (or not) with the change; hold :data:`changes`.
    """
    rows = (await session.execute(select(MCPServer))).scalars().all()
    after = resolve(rows)
    adopted: set[str] = set()
    for row in rows:
        profile = after.get(row.name)
        fresh = profile is not None and profile.tokens_key not in adopted
        if fresh and profile and await _adopt_own_sign_in(session, row, profile):
            adopted.add(profile.tokens_key)
    in_use = {key for profile in after.values() for key in _keys(profile)}
    unused = {key for profile in before.values() for key in _keys(profile)} - in_use
    for row in rows:  # a server's own rows it no longer uses (moved, or never adopted)
        if (own := user_oauth.profile_from_row(row)) is not None:
            unused |= set(_keys(own)) - in_use
    if unused:
        await session.execute(delete(AppSetting).where(AppSetting.key.in_(unused)))
    changed = {name for name, p in after.items() if before.get(name) != p}
    changed |= set(before) - set(after)
    rekeyed = {
        name
        for name in changed
        if (old := before.get(name)) is None
        or (new := after.get(name)) is None
        or _how_it_signs_in(old) != _how_it_signs_in(new)
    }
    grown = {
        name for name, p in after.items() if name in before and _scopes(p) - _scopes(before[name])
    }
    return Plan(changed=frozenset(changed), rekeyed=frozenset(rekeyed), grown=frozenset(grown))


async def install() -> dict[str, OAuthProfile]:
    """Register the profiles of the servers the database holds now.

    Read afresh rather than taken from a :class:`Plan`, so the registry always
    ends at the last committed state, whatever order changes finish in.
    """
    async with SessionLocal() as session:
        rows = (await session.execute(select(MCPServer))).scalars().all()
    profiles = resolve(rows)
    for name in set(user_oauth.registered()) - set(profiles):
        user_oauth.register(name, None)
    for name, profile in profiles.items():
        user_oauth.register(name, profile)
    return profiles


async def granted_scopes(profile: OAuthProfile) -> set[str] | None:
    """The scopes the stored tokens of ``profile`` were granted, if any are stored."""
    from mcp.shared.auth import OAuthToken

    async with SessionLocal() as session:
        row = await session.get(AppSetting, profile.tokens_key)
    try:
        tokens = OAuthToken.model_validate_json(row.value) if row is not None else None
    except ValueError:
        return None
    # No recorded scope says nothing about what's missing: no prompt over it.
    return set(tokens.scope.split()) if tokens is not None and tokens.scope else None

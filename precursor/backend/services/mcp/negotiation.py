"""Which MCP protocol revision a session speaks: the handshake, or the stateless one.

Every session starts with the ``initialize`` handshake, as it always has. A
server that kept no session (no ``Mcp-Session-Id``) forgets what Precursor
declared there by its next request, so it can't ask the user anything. When such
a server offers the stateless revision (2026-07-28, ``server/discover``), the
session moves to it: the SDK then stamps Precursor's capabilities into every
request's ``_meta``, and the server asks through ``InputRequiredResult``
(``services/mcp/input_required.py``).

Handshake first, not ``server/discover`` first (lrivallain/precursor#740): every
MCP SDK server over HTTP also answers the stateless revision, where its
in-call questions (``ctx.elicit``) have no channel back. A server that keeps a
session stays on the handshake, where they work.

What each server turned out to speak is remembered for the process's life,
keyed by name and URL, so the second request is paid once. Only HTTP servers
move: stdio servers and satellites keep a session by nature.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Literal

from mcp import MCPError, types
from mcp.types import (
    CONNECTION_CLOSED,
    INTERNAL_ERROR,
    REQUEST_TIMEOUT,
    UNSUPPORTED_PROTOCOL_VERSION,
)
from mcp_types.version import LATEST_MODERN_VERSION, MODERN_PROTOCOL_VERSIONS
from pydantic import ValidationError

from precursor.backend.config import get_settings
from precursor.backend.services.mcp import input_required

if TYPE_CHECKING:
    from mcp import ClientSession

    from precursor.backend.services.mcp.client import MCPServerEntry

logger = logging.getLogger(__name__)

Era = Literal["handshake", "stateless"]
_LEARNED: dict[tuple[str, str], Era] = {}


def learned(name: str, url: str | None) -> Era | None:
    """What ``name`` at ``url`` turned out to speak, if a connect found out."""
    return _LEARNED.get((name, url or ""))


def forget_all() -> None:
    _LEARNED.clear()
    _MISSES.clear()


def _learn(entry: MCPServerEntry, key: tuple[str, str], era: Era, session: ClientSession) -> None:
    """Remember what this connect found out (only then: never another connect's guess)."""
    _MISSES.pop(key, None)
    if _LEARNED.get(key) != era:
        logger.info(
            "MCP server %s speaks %s",
            entry.name,
            session.protocol_version if era == "stateless" else "the initialize handshake",
        )
    _LEARNED[key] = era


# A probe that got no answer, or a server error, says nothing about whether the
# server offers the revision: ask again next time, up to ``_MAX_MISSES`` times.
# The SDK reports an HTTP error without a JSON-RPC body (a bare 400 or 405 too)
# as ``INTERNAL_ERROR``, so such a refusal costs one probe more before it holds.
_NO_ANSWER = frozenset({CONNECTION_CLOSED, REQUEST_TIMEOUT, INTERNAL_ERROR})
_MAX_MISSES = 2
_MISSES: dict[tuple[str, str], int] = {}


async def _discover(session: ClientSession) -> bool | None:
    """Move ``session`` to the stateless revision if the server offers it.

    ``None`` when the probe got no answer (timed out, connection lost). The SDK's
    ``discover()`` isn't used: it raises a ``RuntimeError`` when no version is
    shared, and a needed sign-in is a ``RuntimeError`` too
    (``WorkIQAuthRequiredError``), which must keep propagating.
    """
    try:
        raw = await session.send_discover(LATEST_MODERN_VERSION)
        result = types.DiscoverResult.model_validate(raw)
    except MCPError as exc:
        logger.debug("server/discover refused: %s", exc)
        return None if exc.code in _NO_ANSWER else False
    except ValidationError:
        return False
    if not any(v in result.supported_versions for v in MODERN_PROTOCOL_VERSIONS):
        return False
    session.adopt(result)
    return True


async def _handshake(session: ClientSession) -> bool:
    """``initialize``; ``False`` when the server only speaks the stateless revision."""
    try:
        await session.initialize()
    except MCPError as exc:
        if exc.code != UNSUPPORTED_PROTOCOL_VERSION:
            raise
        if await _discover(session):
            return False
        raise
    return True


async def connect(session: ClientSession, entry: MCPServerEntry) -> None:
    """Start ``session`` for ``entry`` in the revision the server is best served by."""
    if (
        entry.transport != "streamable_http"
        or not get_settings().mcp_stateless_protocol
        or not input_required.SUPPORTED
    ):
        await session.initialize()
        return
    key = (entry.name, entry.url or "")
    known = _LEARNED.get(key)
    if known == "stateless":
        found = await _discover(session)
        if found:
            _learn(entry, key, "stateless", session)  # answered: a miss streak ends here
            return
        if found is None:  # no answer: the handshake for now, the probe again next time
            if _missed(key):  # never answers now: the first-contact path finds out again
                _LEARNED.pop(key, None)
            await session.initialize()
            return
        known = "handshake"  # it stopped offering it: don't ask twice in one connect
        _learn(entry, key, known, session)
    if not await _handshake(session):
        _learn(entry, key, "stateless", session)
    elif getattr(session, "keeps_session", True):
        # Stateful: the handshake holds, and no probe is spent finding that out.
        _LEARNED.pop(key, None)
    elif known != "handshake":
        await _probe(session, entry, key)


async def _probe(session: ClientSession, entry: MCPServerEntry, key: tuple[str, str]) -> None:
    """After a handshake with a server that kept no session: offer the stateless revision."""
    try:
        found = await _discover(session)
    except Exception:
        # A probe that fails outright (a sign-in it needs, a dropped socket) fails
        # this connect: it isn't sent again, so the next one keeps the handshake.
        _LEARNED[key] = "handshake"
        raise
    if found is not None:
        _learn(entry, key, "stateless" if found else "handshake", session)
        return
    if _missed(key):  # never answers: stop paying for the probe
        _learn(entry, key, "handshake", session)


def _missed(key: tuple[str, str]) -> bool:
    """Count a probe without an answer; ``True`` once there were ``_MAX_MISSES`` in a row."""
    _MISSES[key] = _MISSES.get(key, 0) + 1
    if _MISSES[key] < _MAX_MISSES:
        return False
    del _MISSES[key]
    return True

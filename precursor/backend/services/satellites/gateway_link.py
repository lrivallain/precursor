"""One satellite's connection, on the gateway.

The satellite says ``hello`` first, then MCP sessions run over the socket. A
watcher re-checks the satellite's session every 30 seconds (the remote access
gate does not cut an open socket when a device is revoked) and pushes a fresh
tunnel connect token whenever the tunnel's cached one changes. Liveness is the
WebSocket's own ping and pong, which uvicorn and the satellite both send.
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import logging
from collections.abc import Awaitable, Callable

from starlette.websockets import WebSocket

from precursor.backend.services.remote_access import sessions as store
from precursor.backend.services.satellites import frames, remote_agents
from precursor.backend.services.satellites.entries import mark_offline, mark_online
from precursor.backend.services.satellites.frames import (
    PROTOCOL_CLOSE_CODE,
    REPLACED_CLOSE_CODE,
    REVOKED_CLOSE_CODE,
)
from precursor.backend.services.satellites.hub import SatelliteLink, get_hub
from precursor.backend.services.satellites.online import on_back

logger = logging.getLogger(__name__)

HELLO_TIMEOUT = 15.0
_AGENT_FRAMES = frozenset({"call", "reply", "stream_open", "stream_data", "stream_close"})
WATCH_SECONDS = 30.0


async def close_socket(ws: WebSocket, code: int, reason: str) -> None:
    with contextlib.suppress(Exception):
        await ws.close(code=code, reason=reason)


def _sender(ws: WebSocket) -> Callable[[str], Awaitable[None]]:
    """``send_text``, one frame at a time: several MCP sessions write at once."""
    lock = asyncio.Lock()

    async def send(text: str) -> None:
        async with lock:
            await ws.send_text(text)

    return send


async def _receive_frame(ws: WebSocket) -> dict[str, object] | None:
    """The next frame; ``None`` once the socket is closed."""
    message = await ws.receive()
    if message["type"] == "websocket.disconnect":
        return None
    data = message.get("text")
    return frames.decode(data if data is not None else message.get("bytes") or b"")


async def _hello(ws: WebSocket, name: str) -> dict[str, object] | None:
    try:
        frame = await asyncio.wait_for(_receive_frame(ws), HELLO_TIMEOUT)
    except (TimeoutError, frames.FrameError):
        frame = None
    if frame is None or frame["type"] != "hello" or frame["name"] != name:
        await close_socket(ws, PROTOCOL_CLOSE_CODE, "expected hello")
        return None
    return frame


def _agents_cli(hello: dict[str, object]) -> bool:
    agents = hello.get("agents")
    return isinstance(agents, dict) and agents.get("cli") is True


async def serve(ws: WebSocket, token: str, session: store.RemoteSession) -> None:
    """Run an accepted satellite connection until it closes."""
    hello = await _hello(ws, session.label)
    if hello is None:
        return
    link = SatelliteLink(
        name=session.label,
        session_id=session.id,
        send=_sender(ws),
        close=functools.partial(close_socket, ws),
        version=str(hello.get("version") or "")[:40],
        agents_cli=_agents_cli(hello),
        replay=hello.get("replay") is True,
        boot_id=str(hello.get("boot_id") or "")[:64],
    )
    hub = get_hub()
    old = await hub.attach(link)
    if old is not None:
        await old.close(REPLACED_CLOSE_CODE, "replaced by a newer connection")
    mark_online(link.name)
    logger.info("Satellite %s connected (version %s).", link.name, link.version or "?")
    on_back(link.name)
    watcher = asyncio.create_task(_watch(link, token))
    try:
        await _receive(ws, link)
    finally:
        watcher.cancel()
        link.retire()
        if await hub.detach(link):
            mark_offline(link.name)
        # Its agents' connection to its CLI went with it, even when a newer
        # link already replaced this one (#703, v3d).
        await remote_agents.link_closed(link)
        logger.info("Satellite %s disconnected.", link.name)


async def _receive(ws: WebSocket, link: SatelliteLink) -> None:
    while True:
        try:
            frame = await _receive_frame(ws)
        except frames.FrameError as exc:
            logger.warning("Satellite %s sent a bad frame: %s", link.name, exc)
            await link.close(PROTOCOL_CLOSE_CODE, "bad frame")
            return
        if frame is None:
            return
        session = str(frame.get("session") or "")
        if frame["type"] == "mcp":
            message = frame["message"]
            assert isinstance(message, dict)  # checked by frames.decode
            await link.mux.feed(session, message)
        elif frame["type"] == "close":
            link.mux.close(session)
        elif frame["type"] in _AGENT_FRAMES:
            await remote_agents.handle_frame(link, frame)


async def _still_paired(link: SatelliteLink, token: str) -> bool:
    from precursor.backend.db import SessionLocal

    async with SessionLocal() as db:
        state = await store.load(db)
    entry = store.find(state, token)
    if entry is None or not entry.is_satellite or entry.label != link.name:
        return False
    store.mark_seen(entry)
    if store.needs_touch(entry):
        _state, touched = await store.update(lambda fresh: store.touch(fresh, token))
        return touched is not None
    return True


async def _push_token(link: SatelliteLink, sent: str | None) -> str | None:
    """Send the tunnel's connect token when it changed; returns the one now held."""
    from precursor.backend.services.remote_access.devtunnel_cli import DevTunnelError
    from precursor.backend.services.remote_access.tunnel import get_tunnel

    try:
        current = await get_tunnel().connect_token()
    except DevTunnelError as exc:
        logger.warning("No connect token for satellite %s: %s", link.name, exc)
        return sent
    if current is None or current[0] == sent:
        return sent
    token, valid_until = current
    await link.send(frames.encode("token", token=token, expires_at=valid_until.isoformat()))
    return token


async def _watch(link: SatelliteLink, token: str) -> None:
    sent: str | None = None
    while True:
        try:
            sent = await _push_token(link, sent)
        except Exception as exc:
            logger.debug("Token push to satellite %s failed: %s", link.name, exc)
        await asyncio.sleep(WATCH_SECONDS)
        try:
            paired = await _still_paired(link, token)
        except Exception:
            logger.warning(
                "Could not re-check satellite %s; will try again.", link.name, exc_info=True
            )
            continue
        if not paired:
            await link.close(REVOKED_CLOSE_CODE, "signed out")
            return

"""Satellites of this gateway: pairing and their connection (ADR-0003, issue #701).

Minting a pairing link is local-only. The exchange and the connection come
through the tunnel; the connection checks its satellite session itself, so a
satellite on this very machine (a local request the gate doesn't check) needs
one too.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, WebSocket, status
from sqlalchemy.ext.asyncio import AsyncSession

from precursor.backend import instances
from precursor.backend.db import SessionLocal, get_session
from precursor.backend.routers.deps import require_local
from precursor.backend.schemas.remote import (
    SatellitePair,
    SatellitePairingCreate,
    SatellitePairingRead,
    SatellitePairRead,
    SatelliteShare,
    SatelliteSharesRead,
)
from precursor.backend.services.mcp.client import get_mcp_client_manager
from precursor.backend.services.remote_access import sessions as store
from precursor.backend.services.remote_access.devtunnel_cli import DevTunnelError
from precursor.backend.services.remote_access.gate import session_token
from precursor.backend.services.remote_access.pairing import satellite_codes, satellite_purpose
from precursor.backend.services.remote_access.tunnel import get_tunnel
from precursor.backend.services.satellites import pairing_link
from precursor.backend.services.satellites.entries import enable, sync_entries
from precursor.backend.services.satellites.frames import REVOKED_CLOSE_CODE
from precursor.backend.services.satellites.gateway_link import close_socket, serve
from precursor.backend.services.satellites.shares import read_shares

router = APIRouter(
    prefix="/api/remote/satellites", tags=["remote"], dependencies=[Depends(require_local)]
)
public_router = APIRouter(prefix="/api/remote/satellites", tags=["remote"])


def _conflict(detail: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, detail)


@router.post("/pairing", response_model=SatellitePairingRead)
async def mint_satellite_pairing(
    body: SatellitePairingCreate, session: AsyncSession = Depends(get_session)
) -> SatellitePairingRead:
    if not (await store.load(session)).enabled:
        raise _conflict("Remote access is off.")
    tunnel = get_tunnel()
    url = tunnel.url
    if url is None:
        raise _conflict("Start the tunnel first: the satellite reaches this gateway through it.")
    try:
        instances.validate_name(body.name)  # the commands create an instance of that name
    except instances.InstanceError as exc:
        raise _conflict(str(exc)) from exc
    manager = get_mcp_client_manager()
    if manager.get(body.name) is not None and not manager.is_satellite(body.name):
        raise _conflict(f"'{body.name}' is already the name of an MCP server.")
    try:
        connect = await tunnel.connect_token()
    except DevTunnelError as exc:
        raise _conflict(str(exc)) from exc
    if connect is None:
        raise _conflict("The tunnel is not ready yet; try again in a moment.")
    code, expires_at = satellite_codes.mint(satellite_purpose(body.name))
    link = pairing_link.encode(
        pairing_link.PairingLink(
            url=url, code=code, token=connect[0], name=body.name, tunnel=tunnel.tunnel_id or ""
        )
    )
    return SatellitePairingRead(
        name=body.name,
        link=link,
        commands=[
            f"precursor instance add {body.name} --role satellite",
            f'precursor --instance {body.name} satellite pair "{link}"',
        ],
        expires_at=expires_at,
    )


@router.get("/{name}/shares", response_model=SatelliteSharesRead)
async def satellite_shares(
    name: str, session: AsyncSession = Depends(get_session)
) -> SatelliteSharesRead:
    """What a paired satellite shares, read only (ADR-0003 §16)."""
    if name not in store.satellite_names(await store.load(session)):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Satellite not found")
    shares = await read_shares(name)
    return SatelliteSharesRead(
        online=shares.online,
        roots=[
            SatelliteShare(path=r.path, write=r.write, commands=r.commands, agents=r.agents)
            for r in shares.roots
        ],
        error=shares.error,
    )


@public_router.post("/pair", response_model=SatellitePairRead)
async def pair_satellite(
    body: SatellitePair, session: AsyncSession = Depends(get_session)
) -> SatellitePairRead:
    if not (await store.load(session)).enabled:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    if not satellite_codes.consume(body.code, satellite_purpose(body.name)):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "This pairing link has expired or was already used; make a new one on the gateway.",
        )
    _state, token = await store.update(lambda fresh: store.replace_satellite(fresh, body.name))
    await sync_entries()
    await enable(body.name)
    return SatellitePairRead(name=body.name, token=token)


@public_router.websocket("/connect")
async def connect_satellite(ws: WebSocket) -> None:
    token = session_token(dict(ws.scope))
    async with SessionLocal() as db:
        state = await store.load(db)
    entry = store.find(state, token)
    # Accept before refusing, so the satellite reads the close code (a refused
    # handshake is a bare HTTP 403) and stops retrying.
    await ws.accept()
    if token is None or entry is None or not entry.is_satellite:
        await close_socket(ws, REVOKED_CLOSE_CODE, "not a paired satellite")
        return
    await serve(ws, token, entry)

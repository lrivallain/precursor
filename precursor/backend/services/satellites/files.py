"""A satellite's shared folders, read on demand for the gateway's Files (#703, v3c).

Read only: only the satellite's read tools are reachable from here
(``reading.READ_ONLY_TOOLS``), and its policy decides what each path gives.
Nothing is copied to the gateway; artifacts and canvases stay there.
"""

from __future__ import annotations

import base64
import binascii
from typing import Any

from pydantic import BaseModel, ValidationError

from precursor.backend.schemas.satellite_files import (
    SatelliteBytes,
    SatelliteDirRead,
    SatelliteFileRead,
    SatelliteFilesItem,
    SatelliteRoot,
)
from precursor.backend.services.satellites import reading
from precursor.backend.services.satellites.hub import get_hub

# What a satellite may send at most (``policy.max_read_bytes``' ceiling).
MAX_BYTES = 5_000_000


class UnknownSatellite(LookupError):
    """Not a paired satellite, or its tools are switched off."""


async def listed() -> list[SatelliteFilesItem]:
    """The paired satellites whose tools are on, and whether each is connected."""
    from precursor.backend.db import SessionLocal
    from precursor.backend.services.app_settings import resolve_mcp_enabled
    from precursor.backend.services.mcp.client import get_mcp_client_manager

    async with SessionLocal() as session:
        enabled = await resolve_mcp_enabled(session)
    hub = get_hub()
    names = sorted(n for n in get_mcp_client_manager().satellite_names() if enabled.get(n))
    links = {n: hub.link(n) for n in names}
    return [
        SatelliteFilesItem(
            name=n,
            online=links[n] is not None,
            agents=(link := links[n]) is not None and link.agents_cli,
        )
        for n in names
    ]


async def check(name: str) -> None:
    if name not in {item.name for item in await listed()}:
        raise UnknownSatellite(name)


def _parse[M: BaseModel](model: type[M], payload: Any) -> M:
    try:
        return model.model_validate(payload)
    except ValidationError as exc:
        raise reading.ReadFailed("The satellite's answer couldn't be read.") from exc


async def list_dir(name: str, path: str) -> SatelliteDirRead:
    await check(name)
    return _parse(SatelliteDirRead, await reading.read(name, "list_dir", {"path": path}))


async def roots(name: str) -> list[SatelliteRoot]:
    """What it shares, with the typed failures of the other reads (its refusal, a timeout)."""
    from precursor.backend.services.satellites.shares import _roots

    await check(name)
    payload = await reading.read(name, "list_roots")
    try:
        return [
            SatelliteRoot(path=r.path, write=r.write, commands=r.commands, agents=r.agents)
            for r in _roots(payload)
        ]
    except ValueError as exc:
        raise reading.ReadFailed("The satellite's answer couldn't be read.") from exc


async def read_text(name: str, path: str) -> SatelliteFileRead:
    """A text file, through ``read_bytes``: ``read_file`` sends its text twice (as
    JSON text and structured), which crosses the link's frame from about 4 MB."""
    data, answer = await read_bytes(name, path)
    return SatelliteFileRead(
        path=answer.path,
        size=answer.size,
        offset=answer.offset,
        content=data.decode("utf-8", errors="replace"),
        truncated=answer.truncated,
    )


async def read_bytes(name: str, path: str) -> tuple[bytes, SatelliteBytes]:
    """A file's bytes (up to the satellite's limit) and what it said about them."""
    await check(name)
    answer = _parse(SatelliteBytes, await reading.read(name, "read_bytes", {"path": path}))
    if len(answer.base64) > MAX_BYTES * 4 // 3 + 4:
        raise reading.ReadFailed("The satellite sent more than any satellite may.")
    try:
        data = base64.b64decode(answer.base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise reading.ReadFailed("The satellite's answer couldn't be read.") from exc
    return data, answer

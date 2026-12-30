"""A satellite's shared folders in the gateway's Files, read only (#703, v3c).

Not local-only: a paired phone browses them like the gateway's own browser,
the satellite's policy being the boundary, as for its tools. A file's bytes
are served under the gateway's origin, so an HTML or SVG file is sandboxed
(an opaque origin: no script reaches the gateway or its cookie).
"""

from __future__ import annotations

import mimetypes
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import PureWindowsPath
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import Response

from precursor.backend.schemas.satellite_files import (
    SatelliteDirRead,
    SatelliteFileRead,
    SatelliteFilesItem,
    SatelliteRoot,
    SatelliteRootsRead,
)
from precursor.backend.services.satellites import files, reading
from precursor.backend.services.satellites.hub import SatelliteOffline
from precursor.backend.services.satellites.shares import read_shares

router = APIRouter(prefix="/api/satellite-files", tags=["satellites"])

_PATH = Query(min_length=1, max_length=4096, description="An absolute path on the satellite.")
# Shown in place as they are.
_INLINE = ("image/png", "image/jpeg", "image/gif", "image/webp", "application/pdf")
# Shown in place too, but sandboxed: they could run script with the gateway's origin.
_SANDBOXED = ("text/html", "image/svg+xml", "text/plain", "text/markdown", "text/csv")


@contextmanager
def _answers() -> Iterator[None]:
    """The satellite's failures as HTTP answers the page can show."""
    try:
        yield
    except files.UnknownSatellite as exc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such satellite here.") from exc
    except SatelliteOffline as exc:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, str(exc)) from exc
    except reading.ReadRefused as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(exc)) from exc
    except reading.ReadTimedOut as exc:
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, str(exc)) from exc
    except reading.ReadFailed as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)) from exc


@router.get("", response_model=list[SatelliteFilesItem])
async def list_satellites() -> list[SatelliteFilesItem]:
    return await files.listed()


@router.get("/{name}/roots", response_model=SatelliteRootsRead)
async def satellite_roots(name: str) -> SatelliteRootsRead:
    with _answers():
        await files.check(name)
    shares = await read_shares(name)
    if not shares.online:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, f"Satellite '{name}' is offline.")
    if shares.error is not None:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, shares.error)
    roots = [SatelliteRoot(path=r.path, write=r.write, commands=r.commands) for r in shares.roots]
    return SatelliteRootsRead(roots=roots)


@router.get("/{name}/list", response_model=SatelliteDirRead)
async def satellite_list(name: str, path: str = _PATH) -> SatelliteDirRead:
    with _answers():
        return await files.list_dir(name, path)


@router.get("/{name}/read", response_model=SatelliteFileRead)
async def satellite_read(name: str, path: str = _PATH) -> SatelliteFileRead:
    with _answers():
        return await files.read_text(name, path)


def _file_name(path: str) -> str:
    # Either separator: the satellite may be a Mac or a Windows machine.
    return PureWindowsPath(path).name or "file"


def _disposition(kind: str, name: str) -> str:
    """``Content-Disposition`` for any name: an ASCII fallback, and the name in UTF-8.

    Header values are latin-1: a name with a curly apostrophe (every French macOS screenshot)
    or a CJK name would otherwise fail the response.
    """
    fallback = "".join(c if 32 <= ord(c) < 127 and c not in '"\\' else "_" for c in name)
    return f"{kind}; filename=\"{fallback}\"; filename*=UTF-8''{quote(name, safe='')}"


@router.get(
    "/{name}/raw",
    response_class=Response,
    responses={200: {"content": {"application/octet-stream": {}}, "description": "The bytes."}},
)
async def satellite_raw(name: str, path: str = _PATH, download: bool = False) -> Response:
    with _answers():
        data, answer = await files.read_bytes(name, path)
    # Named and typed from the path asked for, not from what the satellite says.
    file_name = _file_name(path)
    media = mimetypes.guess_type(file_name)[0] or "application/octet-stream"
    inline = (media in _INLINE or media in _SANDBOXED) and not download
    if answer.truncated and not download:
        # A cut image or PDF would only show as broken.
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE,
            f"Over the satellite's read limit ({len(data):,} bytes): download it to get "
            "its first part, or raise max_read_bytes on the satellite.",
        )
    if answer.truncated:
        file_name += ".part"  # never saved as if it were the whole file
    headers = {
        "X-Content-Type-Options": "nosniff",
        # Another site (another dev tunnel shares devtunnels.ms) can't embed it.
        "Cross-Origin-Resource-Policy": "same-origin",
        "Content-Disposition": _disposition("inline" if inline else "attachment", file_name),
        "Cache-Control": "no-store",
        "X-Satellite-Truncated": "1" if answer.truncated else "0",
    }
    if not (inline and media in _INLINE):
        # An HTML page, an SVG, anything downloaded: never the gateway's origin,
        # and no loads from elsewhere (a saved page's trackers).
        headers["Content-Security-Policy"] = (
            "sandbox; default-src 'none'; style-src 'unsafe-inline'; img-src data:"
        )
    return Response(content=data, media_type=media, headers=headers)

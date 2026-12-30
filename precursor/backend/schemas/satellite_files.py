"""A satellite's shared folders, browsed from the gateway's Files (#703, v3c)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel


class SatelliteFilesItem(BaseModel):
    """A paired satellite whose tools are on, as Files lists it."""

    name: str
    online: bool
    # Online, with a Copilot CLI there for this gateway's agents (#703).
    agents: bool = False


class SatelliteRoot(BaseModel):
    path: str
    write: bool = False
    commands: bool = False
    agents: bool = False


class SatelliteRootsRead(BaseModel):
    roots: list[SatelliteRoot]


class SatelliteDirEntry(BaseModel):
    name: str
    type: Literal["dir", "file"]
    size: int | None = None


class SatelliteDirRead(BaseModel):
    """One folder, one level: the satellite lists at most 500 entries."""

    path: str
    entries: list[SatelliteDirEntry]
    truncated: bool = False


class SatelliteFileRead(BaseModel):
    """A text file, up to the satellite's read limit (``truncated`` past it)."""

    path: str
    size: int
    offset: int = 0
    content: str
    truncated: bool = False


class SatelliteBytes(BaseModel):
    """``read_bytes``'s answer, as the satellite sends it (not an API response)."""

    path: str
    size: int
    offset: int = 0
    base64: str
    truncated: bool = False

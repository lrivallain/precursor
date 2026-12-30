"""Remote access to the UI through a tunnel (issue #521)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class RemoteSessionRead(BaseModel):
    id: str
    label: str
    created_at: datetime
    kind: Literal["device", "satellite"] = Field(
        default="device",
        description="A phone or browser, or a satellite lending its tools (its label is its name).",
    )
    online: bool = Field(
        default=False, description="For a satellite: connected to this gateway right now."
    )
    last_used_at: datetime = Field(
        description=(
            "The device's last request: exact while this process runs, "
            "else to within an hour (what was stored)."
        )
    )


class RemoteSessionRename(BaseModel):
    label: str = Field(min_length=1, max_length=120)

    @field_validator("label")
    @classmethod
    def _not_blank_once_cleaned(cls, value: str) -> str:
        # The stored name drops non-printable characters and surrounding
        # spaces: a label with nothing else would silently rename nothing.
        cleaned = "".join(ch for ch in value if ch.isprintable()).strip()
        if not cleaned:
            raise ValueError("The name has no visible characters.")
        return cleaned


class RemoteAccessRead(BaseModel):
    enabled: bool
    sessions: list[RemoteSessionRead]
    # When a pairing code is waiting to be used, until when.
    pairing_expires_at: datetime | None = None


class RemoteAccessUpdate(BaseModel):
    enabled: bool


class PairingCodeRead(BaseModel):
    # Path (no origin) of the pairing link.
    path: str
    expires_at: datetime
    # The full link and its QR code, when the tunnel is up and its address known.
    url: str | None = None
    qr_svg: str | None = None


class RemoteLinkRead(BaseModel):
    """The tunnel's address for a paired device that lost it (no pairing code in it)."""

    url: str
    qr_svg: str


class RemoteContextRead(BaseModel):
    remote: bool = Field(description="True when this request came through a tunnel or proxy.")
    # The absolute origin tools use in links to the app's pages (loopback bind),
    # so the UI can tell those links from other local services.
    app_origin: str = ""


class TunnelStatusRead(BaseModel):
    state: Literal["missing_cli", "signed_out", "stopped", "starting", "active", "error"]
    url: str | None = None
    error: str | None = None
    replaced_at: datetime | None = Field(
        default=None,
        description=(
            "When the saved tunnel was gone and a new one replaced it: devices paired "
            "before keep the old address (a home-screen icon, a bookmark)."
        ),
    )


class TunnelUpdate(BaseModel):
    running: bool
    # On stop: also sign out every paired device.
    revoke_sessions: bool = False


class RemoteHealthRead(BaseModel):
    ok: bool = True


_SATELLITE_NAME = r"^[a-z0-9][a-z0-9-]{0,31}$"


class SatellitePairingCreate(BaseModel):
    name: str = Field(pattern=_SATELLITE_NAME, description="Also its MCP server name.")


class SatellitePairingRead(BaseModel):
    name: str
    link: str = Field(description="The pairing link: tunnel address, one-time code, connect token.")
    commands: list[str] = Field(description="What to run on the satellite's machine, in order.")
    expires_at: datetime


class SatellitePair(BaseModel):
    code: str = Field(min_length=1, max_length=200)
    name: str = Field(pattern=_SATELLITE_NAME)


class SatellitePairRead(BaseModel):
    name: str
    token: str = Field(description="The satellite's session token, shown once.")


class SatelliteShare(BaseModel):
    path: str
    write: bool
    commands: bool
    # An agent of this gateway may run there (#703).
    agents: bool = False


class SatelliteSharesRead(BaseModel):
    """What a satellite shares, as it says itself; changed only on the satellite."""

    online: bool
    roots: list[SatelliteShare] = Field(default_factory=list)
    error: str | None = None

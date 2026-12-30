"""What a satellite shares, as it says itself (read only, for the gateway's UI).

Asked through the satellite's ``list_roots`` tool (``reading``). The gateway
can show it, never change it (ADR-0003 §16).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from precursor.backend.services.satellites import reading
from precursor.backend.services.satellites.hub import SatelliteOffline


@dataclass(frozen=True)
class Share:
    path: str
    write: bool
    commands: bool
    agents: bool = False


@dataclass(frozen=True)
class Shares:
    online: bool
    roots: tuple[Share, ...] = ()
    error: str | None = None


def _roots(payload: Any) -> tuple[Share, ...]:
    if not isinstance(payload, dict) or not isinstance(payload.get("roots"), list):
        raise ValueError("The satellite's answer has no roots.")
    return tuple(
        Share(
            path=str(r["path"]),
            write=r.get("write") is True,
            commands=r.get("commands") is True,
            agents=r.get("agents") is True,
        )
        for r in payload["roots"]
        if isinstance(r, dict) and isinstance(r.get("path"), str)
    )


async def read_shares(name: str) -> Shares:
    """Never raises: offline, or an error to show, or the roots."""
    try:
        payload = await reading.read(name, "list_roots")
    except SatelliteOffline:
        return Shares(online=False)
    except reading.ReadRefused:
        return Shares(online=True, error="The satellite refused to list its folders.")
    except reading.ReadTimedOut as exc:
        return Shares(online=True, error=str(exc))
    except reading.ReadFailed:
        return Shares(online=True, error="The satellite didn't say what it shares; try again.")
    try:
        return Shares(online=True, roots=_roots(payload))
    except ValueError:
        return Shares(online=True, error="The satellite's answer couldn't be read.")

"""Whether a satellite's link is up and sharing, for whoever reads it.

Written by the running satellite into ``satellite-state.json``; read by its
own area, ``satellite status`` and Precursor Manager (another process).
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

from precursor.backend.clock import utcnow

STATE_FILENAME = "satellite-state.json"


@dataclass(frozen=True)
class LinkState:
    connected: bool
    since: str
    gateway: str
    paused: bool = False


def state_path(data_dir: str | Path) -> Path:
    return Path(data_dir) / STATE_FILENAME


def write_link_state(
    data_dir: str | Path, *, connected: bool, gateway: str, paused: bool = False
) -> None:
    path = state_path(data_dir)
    tmp = path.with_suffix(f".json.{os.getpid()}.tmp")
    state = LinkState(
        connected=connected, since=utcnow().isoformat(), gateway=gateway, paused=paused
    )
    tmp.write_text(json.dumps(asdict(state)), encoding="utf-8")
    tmp.replace(path)


def read_link_state(data_dir: str | Path) -> LinkState | None:
    """The link's last published state; ``None`` when unknown or unreadable."""
    try:
        raw = json.loads(state_path(data_dir).read_text(encoding="utf-8"))
        return LinkState(
            connected=raw["connected"] is True,
            since=str(raw["since"]),
            gateway=str(raw["gateway"]),
            paused=raw.get("paused") is True,
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None

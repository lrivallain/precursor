"""A satellite's pairing with its gateway, in ``satellite.json`` in its data dir.

It holds the satellite's session token, so the file is written readable by its
owner only (on POSIX; on Windows the data dir is already per-user).
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass, replace
from pathlib import Path

FILENAME = "satellite.json"


class ConfigError(ValueError):
    pass


@dataclass(frozen=True)
class SatelliteConfig:
    url: str  # the gateway's tunnel address
    name: str
    session_token: str
    connect_token: str
    connect_valid_until: str = ""  # ISO time, from the gateway's last token frame
    tunnel_id: str = ""
    # Sharing paused from the satellite's own area: the link stays down
    # until resumed, across restarts (ADR-0003 §16).
    paused: bool = False

    def with_connect_token(self, token: str, valid_until: str) -> SatelliteConfig:
        return replace(self, connect_token=token, connect_valid_until=valid_until)

    def with_paused(self, paused: bool) -> SatelliteConfig:
        return replace(self, paused=paused)


def path_in(data_dir: str | Path) -> Path:
    return Path(data_dir) / FILENAME


def load(data_dir: str | Path) -> SatelliteConfig | None:
    """The saved pairing, ``None`` if there is none yet."""
    path = path_in(data_dir)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as exc:
        raise ConfigError(f"{path} can't be read ({exc}); pair this satellite again.") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{path} is damaged; pair this satellite again.")
    try:
        texts = {k: str(v) for k, v in raw.items() if k != "paused"}
        config = SatelliteConfig(**texts, paused=raw.get("paused") is True)
    except TypeError as exc:
        raise ConfigError(f"{path} is damaged; pair this satellite again.") from exc
    if not (config.url and config.name and config.session_token):
        raise ConfigError(f"{path} is incomplete; pair this satellite again.")
    return config


def save(data_dir: str | Path, config: SatelliteConfig) -> Path:
    """Write atomically, owner-only, so a crash never leaves half a token."""
    path = path_in(data_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(asdict(config), indent=2) + "\n")
    os.replace(tmp, path)
    return path

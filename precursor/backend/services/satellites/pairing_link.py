"""The pairing link a gateway shows for a new satellite.

One string carries what the satellite needs before it has a session: the
gateway's tunnel address, the one-time pairing code, a tunnel connect token to
pass the relay with, and the satellite's name. Versioned and strictly parsed:
the satellite copies it from a terminal, so a cut or edited link must fail
clearly instead of half-working.
"""

from __future__ import annotations

import base64
import binascii
import json
import re
from dataclasses import dataclass
from urllib.parse import urlsplit

PREFIX = "precursor-satellite:1:"
NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
_MAX_LINK = 16 * 1024


class PairingLinkError(ValueError):
    pass


@dataclass(frozen=True)
class PairingLink:
    url: str  # the gateway's tunnel address, no trailing slash
    code: str
    token: str  # tunnel connect token
    name: str
    # The gateway's tunnel id: a satellite signed in to the dev tunnels CLI with
    # the same account can mint its own connect token after a long absence.
    tunnel: str = ""


def valid_name(name: str) -> bool:
    """A satellite name: also its MCP server name, so its tools read ``name__tool``."""
    return bool(NAME_RE.match(name))


def _check_url(url: str) -> str:
    parts = urlsplit(url)
    local = parts.hostname in {"127.0.0.1", "localhost", "::1"}
    if parts.scheme not in {"https", "http"} or not parts.hostname:
        raise PairingLinkError("The link has no valid gateway address.")
    if parts.scheme == "http" and not local:
        raise PairingLinkError("The gateway address must use https.")
    if parts.path not in {"", "/"} or parts.query or parts.fragment:
        raise PairingLinkError("The gateway address must be an origin.")
    return url.rstrip("/")


def _text(data: dict[str, object], key: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value:
        raise PairingLinkError("The pairing link is incomplete; copy it again.")
    return value


def encode(link: PairingLink) -> str:
    payload = {"url": link.url, "code": link.code, "token": link.token, "name": link.name}
    if link.tunnel:
        payload["tunnel"] = link.tunnel
    raw = json.dumps(payload, separators=(",", ":")).encode()
    return PREFIX + base64.urlsafe_b64encode(raw).decode().rstrip("=")


def parse(text: str) -> PairingLink:
    text = text.strip()
    if len(text) > _MAX_LINK or not text.startswith(PREFIX):
        raise PairingLinkError("This is not a satellite pairing link.")
    body = text[len(PREFIX) :]
    try:
        raw = base64.urlsafe_b64decode(body + "=" * (-len(body) % 4))
        data = json.loads(raw)
    except (binascii.Error, ValueError) as exc:
        raise PairingLinkError("The pairing link is damaged; copy it again.") from exc
    if not isinstance(data, dict):
        raise PairingLinkError("The pairing link is damaged; copy it again.")
    url, code, token, name = (_text(data, key) for key in ("url", "code", "token", "name"))
    if not valid_name(name):
        raise PairingLinkError("The pairing link names an invalid satellite.")
    tunnel = data.get("tunnel", "")
    if not isinstance(tunnel, str):
        raise PairingLinkError("The pairing link is damaged; copy it again.")
    return PairingLink(url=_check_url(url), code=code, token=token, name=name, tunnel=tunnel)

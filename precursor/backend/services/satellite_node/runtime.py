"""A satellite's process: its link to the gateway and its local UI, in one loop.

It claims the data dir (one satellite process per instance), serves the proxy
on its loopback port, then records ``runtime.json`` like the app does, so
``service status``, the tray, the Manager's Open and Stop and the login items
treat it as any instance. Whether the link is up right now goes to
``satellite-state.json``, which the Manager reads.

Signed out by the gateway, it keeps serving: the proxy then shows a page that
says so, and a login item doesn't restart it in a loop.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import socket
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

import uvicorn

from precursor import __version__
from precursor.backend import instances
from precursor.backend.clock import utcnow
from precursor.backend.config import get_settings
from precursor.backend.logging_config import log_path
from precursor.backend.services.satellite_node.link import SatelliteLink, SignedOut
from precursor.backend.services.satellite_node.proxy import SatelliteProxy

logger = logging.getLogger(__name__)

STATE_FILENAME = "satellite-state.json"
HOST = "127.0.0.1"
# The exit code of a satellite that can't run as it is: not paired, or its
# pairing file is damaged. The service path treats it as "nothing to do".
NOT_PAIRED = 2


class SatelliteRunError(RuntimeError):
    pass


@dataclass(frozen=True)
class LinkState:
    connected: bool
    since: str
    gateway: str


def state_path(data_dir: str | Path) -> Path:
    return Path(data_dir) / STATE_FILENAME


def write_link_state(data_dir: str | Path, *, connected: bool, gateway: str) -> None:
    path = state_path(data_dir)
    tmp = path.with_suffix(".json.tmp")
    state = LinkState(connected=connected, since=utcnow().isoformat(), gateway=gateway)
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
        )
    except (OSError, ValueError, KeyError, TypeError):
        return None


def run(data_dir: str, *, port: int, host: str = HOST) -> int:
    """Run the satellite until stopped; the process's exit code."""
    try:
        instances.claim_data_dir(data_dir)
    except instances.DataDirInUseError:
        # Already running (a terminal, a login item): nothing to do, and a zero
        # exit keeps a login item from retrying in a loop.
        logger.info("This satellite already runs; nothing to do.")
        return 0
    from precursor.backend.services.satellite_node.config import ConfigError

    try:
        asyncio.run(serve(data_dir, port, host))
    except (SignedOut, ConfigError) as exc:
        logger.error("%s", exc)
        return NOT_PAIRED
    except SatelliteRunError as exc:
        logger.error("%s", exc)
        return 1
    return 0


def _bind(host: str, port: int) -> socket.socket:
    """The UI's listening socket, bound here: on a busy port uvicorn would
    ``sys.exit()``, which escapes the event loop instead of saying why."""
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    if sys.platform != "win32":  # on Windows it would let two processes share the port
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((host, port))
    except OSError as exc:
        sock.close()
        raise SatelliteRunError(
            f"Port {port} is in use: this satellite can't serve its UI."
        ) from exc
    return sock


async def _started(server: uvicorn.Server, serving: asyncio.Task[None]) -> None:
    while not server.started:
        if serving.done():
            raise SatelliteRunError("The satellite's UI server stopped while starting.")
        await asyncio.sleep(0.05)


async def serve(data_dir: str | Path, port: int, host: str = HOST) -> None:
    """The link and the proxy, until a signal stops the server."""
    from precursor.backend.supervisor import RuntimeState, _clear_state, _write_state

    link = SatelliteLink(
        data_dir,
        on_connected=lambda up: write_link_state(data_dir, connected=up, gateway=link.config.url),
    )
    # Not connected until the link says so: a crash may have left "connected".
    write_link_state(data_dir, connected=False, gateway=link.config.url)
    proxy = SatelliteProxy(lambda: link.config)
    config = uvicorn.Config(
        proxy,
        host=host,
        port=port,
        log_config=None,
        lifespan="off",
        access_log=False,
        # As the app: an open event stream must not hold a stop for ever.
        timeout_graceful_shutdown=get_settings().shutdown_grace_seconds,
    )
    server = uvicorn.Server(config)
    sock = _bind(host, port)
    serving = asyncio.create_task(server.serve(sockets=[sock]))
    linking: asyncio.Task[None] | None = None
    url = f"http://[{host}]:{port}/" if ":" in host else f"http://{host}:{port}/"
    try:
        await _started(server, serving)
        _write_state(
            RuntimeState(
                pid=os.getpid(),
                host=host,
                port=port,
                url=url,
                version=__version__,
                started_at=utcnow().isoformat(),
                log_file=str(log_path()),
            )
        )
        logger.info("Serving the gateway's UI on %s.", url)
        linking = asyncio.create_task(link.run_forever())
        await asyncio.wait({serving, linking}, return_when=asyncio.FIRST_COMPLETED)
        failure = linking.exception() if linking.done() else None
        if isinstance(failure, SignedOut):
            logger.error("%s The local UI now says so.", failure)
            await serving  # until stopped
        elif failure is not None:
            raise SatelliteRunError(f"The link to the gateway failed: {failure}") from failure
    finally:
        server.should_exit = True
        if linking is not None:
            linking.cancel()
        with contextlib.suppress(BaseException):
            await serving
        await proxy.aclose()
        sock.close()
        _clear_state(only_if_pid=os.getpid())
        with contextlib.suppress(OSError):
            state_path(data_dir).unlink()

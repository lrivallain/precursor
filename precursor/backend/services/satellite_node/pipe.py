"""An MCP server the gateway runs, as a stdio command on this satellite (#703, v3d).

The Copilot CLI of an agent that runs here starts this for each MCP server
the gateway serves it (``precursor``): it connects to the satellite's pipe
listener on loopback, names the server by the token of its one argument
(``host:port:token``), then copies stdin to it and its answers to stdout. The
gateway runs the server itself, with its own credentials and database.
"""

from __future__ import annotations

import contextlib
import os
import socket
import sys
import threading


def _copy_in(conn: socket.socket) -> None:
    with contextlib.suppress(OSError):
        while chunk := os.read(sys.stdin.fileno(), 65536):
            conn.sendall(chunk)
    with contextlib.suppress(OSError):
        conn.shutdown(socket.SHUT_WR)


def main() -> int:
    target = sys.argv[1] if len(sys.argv) == 2 else ""
    host, _, rest = target.partition(":")
    port, _, token = rest.partition(":")
    if not (host and port.isdigit() and token):
        print("No pipe target: this runs only for a satellite's agents.", file=sys.stderr)
        return 2
    with socket.create_connection((host, int(port)), timeout=10) as conn:
        conn.settimeout(None)
        conn.sendall(token.encode("ascii") + b"\n")
        threading.Thread(target=_copy_in, args=(conn,), daemon=True).start()
        out = sys.stdout.buffer
        while chunk := conn.recv(65536):
            out.write(chunk)
            out.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

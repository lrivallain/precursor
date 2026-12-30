"""Shared helpers for the backend test suite.

Reuse these instead of re-declaring a local ``_init_db`` / ``_uid`` / setting
writer / topic factory in each test module. Fixtures that need pytest's
machinery live in ``conftest.py``; plain helpers live here.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import socket
import uuid
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import uvicorn
from fastapi.testclient import TestClient

from precursor.backend.db import SessionLocal
from precursor.backend.main import create_app
from precursor.backend.models import AppSetting


def init_db() -> None:
    """Bring the test database to the latest schema.

    The app's lifespan runs ``init_db`` (``alembic upgrade head``), so opening
    and closing a client is enough before touching tables directly.
    """
    with TestClient(create_app()):
        pass


async def set_app_setting(key: str, value: object) -> None:
    """Store a DB-backed setting (JSON-encoded), creating or replacing it."""
    encoded = json.dumps(value)
    async with SessionLocal() as session:
        row = await session.get(AppSetting, key)
        if row is None:
            session.add(AppSetting(key=key, value=encoded))
        else:
            row.value = encoded
        await session.commit()


def unique_id(prefix: str = "t") -> str:
    """A short unique id. Starts with a letter so YAML never reads it as a number."""
    return prefix + uuid.uuid4().hex[:8]


def create_topic(client: TestClient, title: str = "Test topic", **fields: Any) -> dict[str, Any]:
    """Create a topic through the API and return its JSON."""
    res = client.post("/api/topics", json={"title": title, **fields})
    assert res.status_code == 201, res.text
    data: dict[str, Any] = res.json()
    return data


def create_chat(client: TestClient, title: str = "Test chat", **fields: Any) -> dict[str, Any]:
    """Create a side chat through the API and return its JSON."""
    res = client.post("/api/chats", json={"title": title, **fields})
    assert res.status_code == 201, res.text
    data: dict[str, Any] = res.json()
    return data


def local_workspace(client: TestClient, **files: str) -> tuple[dict[str, Any], Path]:
    """Create a local workspace holding ``files`` (``a__b.md`` → ``a/b.md``)."""
    from precursor.backend.config import get_settings

    resp = client.post(
        "/api/workspaces", json={"name": f"Test {uuid.uuid4().hex[:8]}", "kind": "local"}
    )
    assert resp.status_code == 201, resp.text
    ws = resp.json()
    root = Path(get_settings().workspaces_dir) / ws["slug"]
    for name, body in files.items():
        target = root / name.replace("__", "/")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body, encoding="utf-8")
    return ws, root


def isolate_instances(monkeypatch: Any, tmp_path: Path) -> Path:
    """A throwaway instance registry, and none of `select`'s exports (#569).

    Returns the registry root. Every port reads as free.
    """
    from precursor.backend import __main__ as entry
    from precursor.backend import config, instances

    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setattr(instances, "root", lambda: root)
    monkeypatch.setattr(entry, "_port_free", lambda _host, _port: True)
    # `select` writes these into os.environ. Set then delete, so monkeypatch
    # records each one (it ignores deleting an absent key) and restores it.
    for key in (*instances.EXPORTED_VARS, "PRECURSOR_PORT"):
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key)
    config.get_settings.cache_clear()
    return root


def isolate_with_default(monkeypatch: Any, tmp_path: Path) -> Path:
    """:func:`isolate_instances`, with ``default``'s data in ``tmp_path/default``."""
    from precursor.backend import config

    root = isolate_instances(monkeypatch, tmp_path)
    monkeypatch.setenv("PRECURSOR_DATA_DIR", str(tmp_path / "default"))
    config.get_settings.cache_clear()
    return root


def add_work() -> Any:
    """A named instance ``work`` on port 9100."""
    from precursor.backend import instances

    work, _ = instances.add("work", port=9100)
    return work


def runtime_state(port: int, *, pid: int = 1, log_file: str = "") -> Any:
    """A supervisor ``RuntimeState`` for an instance on ``port``."""
    from precursor.backend import supervisor

    return supervisor.RuntimeState(
        pid=pid,
        host="127.0.0.1",
        port=port,
        url=f"http://127.0.0.1:{port}/",
        version="2026.1.0",
        started_at="2026-01-01T00:00:00+00:00",
        log_file=log_file,
    )


def fake_running(monkeypatch: Any, *names: str) -> None:
    """The named instances read as running (on their own port), the rest stopped."""
    from precursor.backend import instances, supervisor, supervisor_fleet

    def status_of(instance: instances.Instance) -> supervisor.Status:
        if instance.name in names:
            return supervisor.Status(True, runtime_state(instances.port_of(instance)))
        return supervisor.Status(False, None)

    monkeypatch.setattr(supervisor_fleet, "status_of", status_of)


def record_supervisor(monkeypatch: Any, *kinds: str) -> list[tuple[str, str]]:
    """Stub the supervisor's ``kinds``; record (kind, instance) per call."""
    from precursor.backend import config, supervisor

    seen: list[tuple[str, str]] = []

    def stub(kind: str) -> Callable[..., Any]:
        def call(*, cfg: config.Settings, **_: object) -> Any:
            seen.append((kind, cfg.instance))
            return False if kind == "stop" else supervisor.Status(False, None)

        return call

    for kind in kinds:
        monkeypatch.setattr(supervisor, kind, stub(kind))
    return seen


def fake_login_items(monkeypatch: Any) -> list[tuple[str, str]]:
    """install/uninstall write and delete the (throwaway) unit file, nothing else."""
    from precursor.backend import autostart

    seen: list[tuple[str, str]] = []

    def install(unit: autostart.Unit) -> None:
        seen.append(("install", unit.instance))
        path = autostart._target_path(unit)
        assert path is not None
        path.write_text("", encoding="utf-8")

    def uninstall(unit: autostart.Unit) -> None:
        seen.append(("uninstall", unit.instance))
        path = autostart._target_path(unit)
        assert path is not None
        path.unlink(missing_ok=True)

    monkeypatch.setattr(autostart, "install", install)
    monkeypatch.setattr(autostart, "uninstall", uninstall)
    return seen


@contextlib.asynccontextmanager
async def serve_asgi(app: Any, *, graceful_shutdown: int | None = None) -> AsyncIterator[str]:
    """Serve ``app`` under uvicorn on a free loopback port; yield its origin.

    ``graceful_shutdown`` caps how long the shutdown waits for open connections.
    """
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = int(sock.getsockname()[1])
    config = uvicorn.Config(
        app,
        host="127.0.0.1",
        port=port,
        log_level="warning",
        timeout_graceful_shutdown=graceful_shutdown,
    )
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            if task.done():
                task.result()
            await asyncio.sleep(0.05)
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, timeout=15)


async def read_asgi_body(receive: Any) -> bytes:
    """The whole body of an ASGI HTTP request (a fake server's handler)."""
    body = b""
    while True:
        event = await receive()
        body += event.get("body", b"")
        if not event.get("more_body"):
            return body


async def answer_loopback(port: int, query: dict[str, str]) -> None:
    """Play the browser: deliver an OAuth redirect once the loopback is listening."""
    for _ in range(200):
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
        except OSError:
            await asyncio.sleep(0.02)
            continue
        writer.write(
            f"GET /callback?{urlencode(query)} HTTP/1.1\r\nHost: localhost\r\n\r\n".encode()
        )
        await writer.drain()
        await reader.read()
        writer.close()
        return
    raise AssertionError("the loopback never started listening")

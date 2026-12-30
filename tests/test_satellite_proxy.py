"""The satellite's local UI: the gateway relayed on loopback (ADR-0003, v2)."""

from __future__ import annotations

import asyncio
import json
import socket
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, PlainTextResponse, Response, StreamingResponse
from starlette.routing import Route

from precursor.backend.services.satellite_node import config, runtime
from precursor.backend.services.satellite_node.proxy import (
    FORBIDDEN,
    RELAY_REFUSED,
    SIGNED_OUT,
    UNREACHABLE,
    SatelliteProxy,
)


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@asynccontextmanager
async def _serve(app: Any) -> AsyncIterator[str]:
    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning", lifespan="off")
    )
    task = asyncio.create_task(server.serve())
    for _ in range(200):
        if server.started:
            break
        await asyncio.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, 10)


GATEWAY_STREAM_CLOSED = asyncio.Event()


def _gateway(origin: list[str]) -> Starlette:
    async def echo(request: Request) -> Response:
        body = await request.body()
        response = JSONResponse(
            {
                "cookie": request.headers.get("cookie"),
                "tunnel": request.headers.get("x-tunnel-authorization"),
                "client_id": request.headers.get("x-client-id"),
                "path": request.url.path,
                "query": request.url.query,
                "body": body.decode(),
            }
        )
        response.set_cookie("__Host-precursor_remote", "renewed")
        return response

    async def events(_request: Request) -> Response:
        async def stream() -> AsyncIterator[bytes]:
            yield b"data: 1\n\n"
            await asyncio.sleep(0.5)
            yield b"data: 2\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream")

    async def endless(_request: Request) -> Response:
        async def stream() -> AsyncIterator[bytes]:
            try:
                yield b"data: hello\n\n"
                await asyncio.sleep(60)
            finally:
                GATEWAY_STREAM_CLOSED.set()

        return StreamingResponse(stream(), media_type="text/event-stream")

    async def redirect_home(_request: Request) -> Response:
        return Response(status_code=302, headers={"location": f"{origin[0]}/topics"})

    async def relay_login(_request: Request) -> Response:
        return Response(status_code=302, headers={"location": "https://login.example/x"})

    async def denied(_request: Request) -> Response:
        return PlainTextResponse("no", status_code=401)

    return Starlette(
        routes=[
            Route("/echo", echo, methods=["GET", "POST"]),
            Route("/api/echo", echo, methods=["GET", "POST"]),
            Route("/api/events", events),
            Route("/api/endless", endless),
            Route("/home", redirect_home),
            Route("/login", relay_login),
            Route("/api/login", relay_login),
            Route("/topics/1", denied),
            Route("/api/denied", denied),
        ]
    )


@asynccontextmanager
async def _setup() -> AsyncIterator[tuple[httpx.AsyncClient, list[config.SatelliteConfig]]]:
    origin: list[str] = []
    async with _serve(_gateway(origin)) as gateway:
        origin.append(gateway)
        live = [config.SatelliteConfig(gateway, "mac", "s3cret", "conn-1")]
        proxy = SatelliteProxy(lambda: live[0])
        async with _serve(proxy) as local, httpx.AsyncClient(base_url=local) as client:
            yield client, live
        await proxy.aclose()


async def test_credentials_are_injected_and_the_browsers_are_not() -> None:
    async with _setup() as (client, _live):
        reply = await client.post(
            "/api/echo?x=1",
            content="hello",
            headers={"Cookie": "other-app=secret", "X-Client-Id": "page"},
        )
    seen = reply.json()
    assert seen["cookie"] == "__Host-precursor_remote=s3cret"
    assert seen["tunnel"] == "tunnel conn-1"
    assert seen["client_id"] == "page"
    assert (seen["path"], seen["query"], seen["body"]) == ("/api/echo", "x=1", "hello")
    assert "set-cookie" not in reply.headers


async def test_a_renewed_connect_token_applies_to_the_next_request() -> None:
    async with _setup() as (client, live):
        live[0] = live[0].with_connect_token("conn-2", "")
        seen = (await client.get("/api/echo")).json()
    assert seen["tunnel"] == "tunnel conn-2"


async def test_server_sent_events_arrive_as_they_come() -> None:
    async with _setup() as (client, _live), client.stream("GET", "/api/events") as response:
        started = time.monotonic()
        chunks = response.aiter_raw()
        first = await anext(chunks)
        assert b"data: 1" in first
        assert time.monotonic() - started < 0.4  # not held until the stream ends


@pytest.mark.parametrize(
    "headers",
    [
        {"Host": "evil.example"},
        {"Origin": "https://evil.example"},
        # Loopback, but another local app's page: not this address.
        {"Origin": "http://127.0.0.1:5173"},
        {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Mode": "cors"},
    ],
)
async def test_a_page_that_is_not_local_is_refused(headers: dict[str, str]) -> None:
    async with _setup() as (client, _live):
        reply = await client.get("/api/echo", headers=headers)
    assert reply.status_code == 403 and reply.content == FORBIDDEN


async def test_redirects_stay_here_and_dead_ends_get_a_page() -> None:
    async with _setup() as (client, _live):
        home = await client.get("/home")
        assert home.status_code == 302 and home.headers["location"] == "/topics"
        assert (await client.get("/login")).content == RELAY_REFUSED
        # The SPA reads API answers itself: passed through as they are.
        assert (await client.get("/api/login")).headers["location"] == "https://login.example/x"
        signed_out = await client.get("/topics/1")
        assert signed_out.status_code == 401 and signed_out.content == SIGNED_OUT
        assert (await client.get("/api/denied")).text == "no"


async def test_an_unreachable_gateway_gets_a_page() -> None:
    dead = config.SatelliteConfig(f"http://127.0.0.1:{_free_port()}", "mac", "s", "c")
    proxy = SatelliteProxy(lambda: dead)
    async with _serve(proxy) as local, httpx.AsyncClient(base_url=local) as client:
        reply = await client.get("/")
    await proxy.aclose()
    assert reply.status_code == 502 and reply.content == UNREACHABLE


def test_the_link_state_round_trips_and_a_bad_file_reads_as_unknown(tmp_path: Path) -> None:
    assert runtime.read_link_state(tmp_path) is None
    runtime.write_link_state(tmp_path, connected=True, gateway="https://g")
    state = runtime.read_link_state(tmp_path)
    assert state is not None and state.connected and state.gateway == "https://g"
    runtime.state_path(tmp_path).write_text(json.dumps({"connected": "yes"}))
    assert runtime.read_link_state(tmp_path) is None


async def test_the_runtime_records_its_url_and_clears_it_on_stop(tmp_path: Path) -> None:
    from precursor.backend import supervisor

    unreachable = f"http://127.0.0.1:{_free_port()}"
    config.save(tmp_path, config.SatelliteConfig(unreachable, "mac", "s", "c"))
    port = _free_port()
    serving = asyncio.create_task(runtime.serve(tmp_path, port))
    for _ in range(200):
        state = supervisor.status().state
        if state is not None:
            break
        await asyncio.sleep(0.05)
    assert state is not None and state.url == f"http://127.0.0.1:{port}/"
    async with httpx.AsyncClient() as client:
        page = await client.get(state.url)
        probe = (await client.get(f"{state.url}_satellite-probe")).json()
        # The area on its own socket, the other loopback family (ADR-0003 §16).
        assert probe["area"] == f"http://[::1]:{port}/_satellite/"
        area = await client.get(f"http://[::1]:{port}/_satellite/api/state")
        assert area.status_code == 200 and area.json()["gateway_ui"] == state.url
    assert page.status_code == 502  # the UI is up, its gateway isn't
    serving.cancel()
    with pytest.raises(asyncio.CancelledError):
        await serving
    assert supervisor.status().state is None


async def test_a_busy_port_is_a_clear_error(tmp_path: Path) -> None:
    config.save(tmp_path, config.SatelliteConfig("http://127.0.0.1:9", "mac", "s", "c"))
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        with pytest.raises(runtime.SatelliteRunError, match="in use"):
            await runtime.serve(tmp_path, port)


async def test_a_closed_tab_closes_its_stream_to_the_gateway() -> None:
    GATEWAY_STREAM_CLOSED.clear()
    async with _setup() as (client, _live):
        async with client.stream("GET", "/api/endless") as response:
            assert b"hello" in await anext(response.aiter_raw())
        await asyncio.wait_for(GATEWAY_STREAM_CLOSED.wait(), 5)


async def test_a_request_target_that_is_not_a_path_is_refused() -> None:
    sent: list[dict[str, Any]] = []
    proxy = SatelliteProxy(lambda: config.SatelliteConfig("https://gw.example", "mac", "s", "c"))

    async def receive() -> dict[str, Any]:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {
        "type": "http",
        "method": "GET",
        "path": "@evil.example/x",
        "raw_path": b"@evil.example/x",
        "query_string": b"",
        "headers": [(b"host", b"127.0.0.1:9002")],
        "client": ("127.0.0.1", 50000),
    }
    await proxy(scope, receive, send)
    await proxy.aclose()
    assert sent[0]["status"] == 400


def test_an_unpaired_satellite_says_so_and_exits_quietly(tmp_path: Path) -> None:
    assert runtime.run(str(tmp_path), port=_free_port()) == runtime.NOT_PAIRED


async def test_no_other_site_can_frame_the_ui() -> None:
    async with _setup() as (client, _live):
        proxied = await client.get("/api/echo")
        refused = await client.get("/api/echo", headers={"Host": "evil.example"})
    for reply in (proxied, refused):
        assert reply.headers["x-frame-options"] == "SAMEORIGIN"
        assert reply.headers["content-security-policy"] == "frame-ancestors 'self'"


async def test_leaving_before_the_gateway_answers_ends_the_request() -> None:
    # A gateway that accepts the connection and never answers.
    silent = socket.socket()
    silent.bind(("127.0.0.1", 0))
    silent.listen()
    gateway = f"http://127.0.0.1:{silent.getsockname()[1]}"
    proxy = SatelliteProxy(lambda: config.SatelliteConfig(gateway, "mac", "s", "c"))
    calls = 0

    async def receive() -> dict[str, Any]:
        nonlocal calls
        calls += 1
        if calls == 1:
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.sleep(0.2)
        return {"type": "http.disconnect"}

    async def send(_message: dict[str, Any]) -> None:
        pass

    scope = {
        "type": "http",
        "method": "GET",
        "path": "/api/slow",
        "raw_path": b"/api/slow",
        "query_string": b"",
        "headers": [(b"host", b"127.0.0.1:9002")],
        "client": ("127.0.0.1", 50000),
    }
    try:
        await asyncio.wait_for(proxy(scope, receive, send), 5)
    finally:
        await proxy.aclose()
        silent.close()

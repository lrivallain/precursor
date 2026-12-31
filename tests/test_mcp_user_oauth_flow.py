"""A user-added MCP server signing in with OAuth, end to end, like Google Workspace.

The fake provider is one loopback ASGI app playing the MCP server, its
protected-resource metadata, the authorization server and its token endpoint.
Like Google's servers it answers ``initialize`` and ``tools/list`` without a
token and refuses only ``tools/call``, and its client is confidential (a secret).
The browser is played by a task answering the loopback redirect.
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import socket
from collections.abc import AsyncIterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, parse_qsl, unquote, urlsplit

import pytest
from mcp.shared.auth import OAuthToken

import precursor.backend.services.mcp.workiq_preview as wp
from precursor.backend.db import SessionLocal, init_db
from precursor.backend.models import AppSetting, MCPServer
from precursor.backend.services.mcp import auth_trace, user_oauth
from precursor.backend.services.mcp.client import MCPClientManager, MCPToolAuthRequired
from tests.support import answer_loopback, read_asgi_body, serve_asgi

CLIENT_ID = "client-123.apps.example"
SECRET = "s3cret-never-logged"


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@dataclass
class _Provider:
    origin: str
    token_requests: list[dict[str, str]] = field(default_factory=list)
    issued: int = 0
    # Rotating refresh tokens with reuse detection: only the latest one is honoured.
    rotate: bool = False
    refresh_token: str = "refresh-1"
    # No protected-resource metadata; the authorization server lives under this path.
    no_prm: bool = False
    as_path: str = ""
    paths: list[str] = field(default_factory=list)
    # How the token endpoint takes the secret, and what the resource advertises.
    auth_methods: tuple[str, ...] = ("client_secret_post",)
    advertised: str | None = None
    # Dynamic client registration (RFC 7591), published when set; each client gets
    # ``registered_method`` and, for a secret method, a secret of its own.
    registration: bool = False
    registered_method: str = "none"
    registrations: list[dict[str, Any]] = field(default_factory=list)
    clients: dict[str, str | None] = field(default_factory=dict)
    # Metadata the registration answers with in place of what was asked (RFC 7591 §3.2.1).
    registered_overrides: dict[str, Any] = field(default_factory=dict)

    @property
    def issuer(self) -> str:
        return f"{self.origin}{self.as_path}"

    @property
    def url(self) -> str:
        return f"{self.origin}/mcp/v1"


def _mcp_result(message: dict[str, Any]) -> dict[str, Any]:
    if message["method"] == "initialize":
        return {
            "protocolVersion": message["params"]["protocolVersion"],
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "fake-gmail", "version": "1"},
        }
    if message["method"] == "tools/list":
        return {"tools": [{"name": "search", "inputSchema": {"type": "object"}}]}
    return {"content": [{"type": "text", "text": "found"}], "isError": False}


async def _respond(send: Any, status: int, body: Any, headers: list[Any] | None = None) -> None:
    raw = b"" if body is None else json.dumps(body).encode()
    hdrs = [(b"content-type", b"application/json"), *(headers or [])]
    await send({"type": "http.response.start", "status": status, "headers": hdrs})
    await send({"type": "http.response.body", "body": raw})


def _metadata(provider: _Provider, path: str) -> Any:
    """Google's shapes: the resource lists its issuer with a trailing slash, and
    the issuer publishes OpenID discovery only, with a token endpoint of its own."""
    if path.startswith("/.well-known/oauth-protected-resource") and not provider.no_prm:
        advertised = provider.advertised or f"{provider.issuer}/"
        return {"resource": provider.url, "authorization_servers": [advertised]}
    if path == f"/.well-known/openid-configuration{provider.as_path}":
        return {
            "issuer": provider.issuer,
            "authorization_endpoint": f"{provider.origin}/o/oauth2/v2/auth",
            "token_endpoint": f"{provider.origin}/oauth/token",
            "response_types_supported": ["code"],
            "token_endpoint_auth_methods_supported": list(provider.auth_methods),
            **(
                {"registration_endpoint": f"{provider.origin}/oauth/register"}
                if provider.registration
                else {}
            ),
        }
    return None


def _register_client(provider: _Provider, body: dict[str, Any]) -> tuple[int, Any]:
    provider.registrations.append(body)
    client_id = f"registered-{len(provider.registrations)}"
    secret = None if provider.registered_method == "none" else f"minted-{client_id}"
    provider.clients[client_id] = secret
    reply = {
        **body,
        **provider.registered_overrides,
        "client_id": client_id,
        "token_endpoint_auth_method": provider.registered_method,
    }
    return 201, reply if secret is None else {**reply, "client_secret": secret}


def _authenticates(provider: _Provider, form: dict[str, str], basic: bytes) -> bool:
    if form.get("client_id") in provider.clients:  # a registered client, by its own secret
        return form.get("client_secret") == provider.clients[form["client_id"]]
    return _secret_of(provider, form, basic) == SECRET


def _secret_of(provider: _Provider, form: dict[str, str], basic: bytes) -> str | None:
    """The client secret, sent the one way this server accepts."""
    if "client_secret_post" in provider.auth_methods:
        return form.get("client_secret")
    if form.get("client_secret") or not basic.startswith(b"Basic "):
        return None
    _client, _, secret = base64.b64decode(basic[6:]).decode().partition(":")
    return unquote(secret)


def _token(provider: _Provider, form: dict[str, str], basic: bytes = b"") -> tuple[int, Any]:
    provider.token_requests.append(form)
    if not _authenticates(provider, form, basic):
        return 401, {"error": "invalid_client"}
    if form["grant_type"] == "refresh_token" and provider.rotate:
        if form["refresh_token"] != provider.refresh_token:
            provider.refresh_token = "revoked"  # reuse: the whole family goes
            return 400, {"error": "invalid_grant"}
        provider.refresh_token = f"refresh-{provider.issued + 2}"
    provider.issued += 1
    return 200, {
        "access_token": f"good-{provider.issued}",
        "token_type": "Bearer",
        "expires_in": 3600,
        "refresh_token": provider.refresh_token,
    }


async def _mcp(provider: _Provider, send: Any, message: dict[str, Any], auth: bytes) -> None:
    if "id" not in message:
        await _respond(send, 202, None)
    elif message.get("method") == "tools/call" and not auth.startswith(b"Bearer good-"):
        challenge = (
            "Bearer"
            if provider.no_prm
            else f'Bearer resource_metadata="{provider.origin}'
            '/.well-known/oauth-protected-resource/mcp/v1"'
        )
        await _respond(send, 401, None, [(b"www-authenticate", challenge.encode())])
    elif message.get("method") == "ping":
        await _respond(send, 200, {"jsonrpc": "2.0", "id": message["id"], "result": {}})
    else:
        reply = {"jsonrpc": "2.0", "id": message["id"], "result": _mcp_result(message)}
        await _respond(send, 200, reply)


def _app(provider: _Provider) -> Any:
    async def app(scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            return
        body = await read_asgi_body(receive)
        path = scope["path"]
        provider.paths.append(path)
        if (metadata := _metadata(provider, path)) is not None:
            await _respond(send, 200, metadata)
        elif path == "/oauth/register" and provider.registration:
            await _respond(send, *_register_client(provider, json.loads(body)))
        elif path == "/oauth/token":
            basic = dict(scope["headers"]).get(b"authorization", b"")
            await _respond(send, *_token(provider, dict(parse_qsl(body.decode())), basic))
        elif path == "/mcp/v1" and scope["method"] == "POST":
            auth = dict(scope["headers"]).get(b"authorization", b"")
            await _mcp(provider, send, json.loads(body or b"{}"), auth)
        else:
            await _respond(send, 404, None)

    return app


@contextlib.asynccontextmanager
async def _serve() -> AsyncIterator[_Provider]:
    provider = _Provider(origin="")
    # A client the flow abandoned mid-stream must not hold the shutdown up.
    async with serve_asgi(_app(provider), graceful_shutdown=3) as origin:
        provider.origin = origin
        yield provider


def _profile(provider: _Provider, server_id: int) -> Any:
    row = MCPServer(
        id=server_id,
        name=f"gmail-{server_id}",
        transport="streamable_http",
        url=provider.url,
        auth="oauth",
        oauth_client_id=CLIENT_ID,
        oauth_client_secret=SECRET,
        oauth_scopes="https://example/auth/gmail.readonly, openid",
        oauth_auth_params_json=json.dumps({"access_type": "offline", "prompt": "consent"}),
    )
    profile = user_oauth.profile_from_row(row)
    assert profile is not None
    # A private loopback port: never the real instance's fixed one.
    return replace(profile, redirect_port=_free_port())


@pytest.fixture
async def clean_profiles() -> AsyncIterator[list[Any]]:
    await init_db()
    used: list[Any] = []
    yield used
    for profile in used:
        user_oauth.register(profile.server, None)
        await wp.clear_workiq_oauth_tokens(profile, reason="test")


async def _sign_in(profile: Any, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Run the manual sign-in with a browser that approves; return the auth URLs."""
    urls: list[str] = []
    pending: list[asyncio.Task[None]] = []

    async def _browser(_server: str, url: str) -> None:
        urls.append(url)
        state = parse_qs(urlsplit(url).query)["state"][0]
        query = {"code": "the-code", "state": state}
        pending.append(asyncio.create_task(answer_loopback(profile.redirect_port, query)))

    monkeypatch.setattr(wp, "publish_mcp_auth_url", _browser)
    try:
        await wp.reauthenticate_workiq(profile=profile, open_system_browser=False)
    finally:
        for task in pending:
            with contextlib.suppress(BaseException):
                await task
    return urls


async def test_sign_in_asks_for_the_configured_client_scopes_and_params(
    clean_profiles: list[Any], monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    async with _serve() as provider:
        profile = _profile(provider, 9001)
        clean_profiles.append(profile)

        # The server never challenges initialize: the sign-in must ask anyway.
        urls = await _sign_in(profile, monkeypatch)

    assert len(urls) == 1
    params = {k: v[0] for k, v in parse_qs(urlsplit(urls[0]).query).items()}
    assert urlsplit(urls[0]).path == "/o/oauth2/v2/auth"
    assert params["client_id"] == CLIENT_ID
    assert params["scope"] == "https://example/auth/gmail.readonly openid"  # no offline_access
    assert (params["access_type"], params["prompt"]) == ("offline", "consent")
    assert params["redirect_uri"] == f"http://localhost:{profile.redirect_port}/callback"
    exchange = provider.token_requests[0]
    assert (exchange["grant_type"], exchange["client_secret"]) == ("authorization_code", SECRET)
    tokens = await wp.DbTokenStorage(profile).get_tokens()
    assert tokens is not None and tokens.access_token == "good-1"
    assert SECRET not in caplog.text
    assert SECRET not in json.dumps(auth_trace.snapshot(), default=str)


async def _call(manager: MCPClientManager, name: str) -> Any:
    tools = await manager.acquire([name])
    try:
        return await tools.call_tool(name, "search", {})
    finally:
        await tools.aclose()


def _register(manager: MCPClientManager, profile: Any) -> None:
    user_oauth.register(profile.server, profile)
    manager.register_user_entry(
        name=profile.server,
        transport="streamable_http",
        url=profile.url,
        command=None,
        args=[],
        headers=None,
        auth_provider=wp.build_oauth_provider(profile=profile),
    )


async def _call_registered(profile: Any) -> Any:
    """Call a tool on ``profile``'s server through a fresh manager, as a turn would."""
    manager = MCPClientManager()
    _register(manager, profile)
    try:
        return await asyncio.wait_for(_call(manager, profile.server), timeout=30)
    finally:
        await manager.aclose()


async def test_a_401_on_tools_call_asks_for_a_sign_in(clean_profiles: list[Any]) -> None:
    async with _serve() as provider:
        profile = _profile(provider, 9002)
        clean_profiles.append(profile)
        manager = MCPClientManager()
        _register(manager, profile)
        try:
            with pytest.raises(MCPToolAuthRequired) as raised:
                await asyncio.wait_for(_call(manager, profile.server), timeout=30)
        finally:
            await manager.aclose()

    assert raised.value.server == profile.server
    entry = manager.get(profile.server)
    assert entry is not None and entry.state == "needs_auth"


async def test_an_expired_token_is_refreshed_with_the_secret(
    clean_profiles: list[Any], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    async with _serve() as provider:
        profile = _profile(provider, 9003)
        clean_profiles.append(profile)
        storage = wp.DbTokenStorage(profile)
        await storage.set_tokens(
            OAuthToken(
                access_token="stale",
                token_type="Bearer",
                expires_in=3600,
                refresh_token="refresh-1",
            )
        )
        stale = json.dumps((datetime.now(UTC) - timedelta(hours=2)).isoformat())
        async with SessionLocal() as session:
            row = await session.get(AppSetting, profile.issued_at_key)
            assert row is not None
            row.value = stale
            await session.commit()

        result = await _call_registered(profile)

    assert result.content[0].text == "found"
    refresh = provider.token_requests[0]
    assert (refresh["grant_type"], refresh["client_secret"]) == ("refresh_token", SECRET)
    tokens = await storage.get_tokens()
    assert tokens is not None and tokens.access_token == "good-1"
    assert SECRET not in caplog.text


async def test_a_refused_refresh_adopts_tokens_a_sibling_already_renewed(
    clean_profiles: list[Any],
) -> None:
    import httpx2

    profile = replace(_profile(_Provider(origin="http://127.0.0.1:9"), 9004), url="http://x/mcp")
    clean_profiles.append(profile)
    storage = wp.DbTokenStorage(profile)
    spent = OAuthToken(access_token="old", token_type="Bearer", refresh_token="r-old")
    await storage.set_tokens(
        OAuthToken(access_token="new", token_type="Bearer", expires_in=3600, refresh_token="r-new")
    )
    provider = wp.build_oauth_provider(profile=profile)
    provider.context.current_tokens = spent

    refused = httpx2.Response(400, json={"error": "invalid_grant"})
    assert await provider._handle_refresh_response(refused) is True
    assert provider.context.current_tokens.access_token == "new"  # type: ignore[union-attr]
    assert provider.context.is_token_valid()

    # Nothing newer stored: the refusal stands and the SDK escalates as before.
    provider.context.current_tokens = await storage.get_tokens()
    assert await provider._handle_refresh_response(refused) is False


def test_a_secret_goes_in_basic_auth_only_when_the_server_requires_it() -> None:
    from mcp.shared.auth import OAuthClientInformationFull, OAuthMetadata

    from precursor.backend.services.mcp.oauth_profile import with_supported_auth_method

    client = OAuthClientInformationFull(
        client_id="c",
        client_secret="s",
        redirect_uris=["http://localhost:1/callback"],
        token_endpoint_auth_method="client_secret_post",
    )

    def meta(methods: list[str] | None) -> OAuthMetadata:
        return OAuthMetadata(
            issuer="https://as.example",
            authorization_endpoint="https://as.example/authorize",
            token_endpoint="https://as.example/token",
            token_endpoint_auth_methods_supported=methods,
        )

    basic = with_supported_auth_method(client, meta(["client_secret_basic"]))
    assert basic is not None and basic.token_endpoint_auth_method == "client_secret_basic"
    # RFC 8414: an omitted list means client_secret_basic.
    omitted = with_supported_auth_method(client, meta(None))
    assert omitted is not None and omitted.token_endpoint_auth_method == "client_secret_basic"
    for methods in (["client_secret_post", "client_secret_basic"], ["private_key_jwt"]):
        same = with_supported_auth_method(client, meta(methods))
        assert same is not None and same.token_endpoint_auth_method == "client_secret_post"
    public = client.model_copy(update={"client_secret": None})
    assert with_supported_auth_method(public, meta(["client_secret_basic"])) is public


@pytest.mark.parametrize(
    ("expected", "published", "accepted"),
    [
        # Google: the resource lists the bare origin, which a URL renders with a slash.
        ("https://accounts.google.com/", "https://accounts.google.com", True),
        ("https://as.example", "https://as.example/", True),
        ("https://as.example/", "https://as.example/", True),
        # Only a root issuer: a path, or another host, still has to match exactly.
        ("https://as.example/tenant/", "https://as.example/tenant", False),
        ("https://as.example/", "https://evil.example", False),
    ],
)
def test_a_root_issuer_matches_with_or_without_its_slash(
    expected: str, published: str, accepted: bool
) -> None:
    import mcp.client.auth.oauth2 as sdk
    from mcp.client.auth import OAuthFlowError
    from mcp.shared.auth import OAuthMetadata

    import precursor.backend.services.mcp.oauth_profile  # noqa: F401  (rebinds the check)

    metadata = OAuthMetadata.model_validate(
        {
            "issuer": published,
            "authorization_endpoint": "https://as.example/authorize",
            "token_endpoint": "https://as.example/token",
        }
    )
    if accepted:
        sdk.validate_metadata_issuer(metadata, expected)
    else:
        with pytest.raises(OAuthFlowError):
            sdk.validate_metadata_issuer(metadata, expected)


async def test_google_sign_in_needs_no_discovery_ahead_of_the_flow(
    clean_profiles: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _down(*_args: Any) -> None:
        return None  # the up-front discovery failed (and is cached as failed)

    monkeypatch.setattr(wp, "_discover_authorization_server", _down)
    async with _serve() as provider:
        profile = _profile(provider, 9012)
        clean_profiles.append(profile)
        urls = await _sign_in(profile, monkeypatch)

    assert len(urls) == 1
    tokens = await wp.DbTokenStorage(profile).get_tokens()
    assert tokens is not None and tokens.access_token == "good-1"


async def _store_expired(profile: Any, refresh_token: str | None) -> wp.DbTokenStorage:
    """Store tokens issued two hours ago, so they expired an hour ago."""
    storage = wp.DbTokenStorage(profile)
    await storage.set_tokens(
        OAuthToken(
            access_token="stale", token_type="Bearer", expires_in=3600, refresh_token=refresh_token
        )
    )
    async with SessionLocal() as session:
        row = await session.get(AppSetting, profile.issued_at_key)
        assert row is not None
        row.value = json.dumps((datetime.now(UTC) - timedelta(hours=2)).isoformat())
        await session.commit()
    return storage


async def test_a_rotated_refresh_token_is_never_presented_twice(
    clean_profiles: list[Any], caplog: pytest.LogCaptureFixture
) -> None:
    import httpx2

    caplog.set_level(logging.DEBUG)
    call = {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "search"}}
    async with _serve() as provider:
        provider.rotate = True
        provider.refresh_token = "refresh-0"
        profile = _profile(provider, 9005)
        clean_profiles.append(profile)
        await _store_expired(profile, "refresh-0")

        # Two holders of the credential load the same, expired tokens.
        first = wp.build_oauth_provider(profile=profile)
        second = wp.build_oauth_provider(profile=profile)
        await second._initialize()
        async with httpx2.AsyncClient(auth=first) as client:
            assert (await client.post(provider.url, json=call)).status_code == 200
        # The second renews nothing: it takes the tokens the first stored.
        async with httpx2.AsyncClient(auth=second) as client:
            assert (await client.post(provider.url, json=call)).status_code == 200

        refreshes = [r for r in provider.token_requests if r["grant_type"] == "refresh_token"]
        assert [r["refresh_token"] for r in refreshes] == ["refresh-0"]
        assert second.context.current_tokens.access_token == "good-1"  # type: ignore[union-attr]

        # A revoked family: the refusal surfaces as a sign-in, and no secret is logged.
        provider.refresh_token = "revoked"
        await _store_expired(profile, "refresh-2")
        third = wp.build_oauth_provider(profile=profile)
        with pytest.raises(BaseException) as raised:
            async with httpx2.AsyncClient(auth=third) as client:
                await client.post(provider.url, json=call)
    assert raised.errisinstance(wp.WorkIQAuthRequiredError)
    assert SECRET not in caplog.text
    assert SECRET not in json.dumps(auth_trace.snapshot(), default=str)


async def test_user_servers_never_fall_back_to_another_redirect_port(
    clean_profiles: list[Any],
) -> None:
    profile = _profile(_Provider(origin="http://127.0.0.1:9"), 9006)
    clean_profiles.append(profile)
    with socket.socket() as squatter:
        # Another sign-in (or instance) holds the registered port.
        squatter.bind(("127.0.0.1", profile.redirect_port))
        squatter.listen()
        with pytest.raises(wp.WorkIQAuthPortBusyError):
            await wp.reauthenticate_workiq(profile=profile, open_system_browser=False)


async def test_an_entered_authorization_server_with_a_path_is_discovered(
    clean_profiles: list[Any],
) -> None:
    async with _serve() as provider:
        provider.no_prm = True
        provider.as_path = "/realms/work"
        profile = replace(_profile(provider, 9007), authorization_server=provider.issuer)
        clean_profiles.append(profile)
        await _store_expired(profile, "refresh-1")

        result = await _call_registered(profile)

    assert result.content[0].text == "found"
    assert [r["grant_type"] for r in provider.token_requests] == ["refresh_token"]
    assert "/token" not in provider.paths  # never the resource server's own /token


async def test_no_token_request_without_a_known_token_endpoint(clean_profiles: list[Any]) -> None:
    import httpx2

    from precursor.backend.services.mcp.oauth_refresh import AuthorizationServerUnknownError

    call = {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "search"}}
    async with _serve() as provider:
        provider.no_prm = True  # and no authorization server entered: nothing to discover
        profile = _profile(provider, 9008)
        clean_profiles.append(profile)
        await _store_expired(profile, "refresh-1")
        with pytest.raises(AuthorizationServerUnknownError):
            async with httpx2.AsyncClient(auth=wp.build_oauth_provider(profile=profile)) as c:
                await c.post(provider.url, json=call)

    assert provider.token_requests == []
    assert "/token" not in provider.paths and "/oauth/token" not in provider.paths


async def test_agents_get_the_bearer_and_nothing_once_it_is_dead(
    clean_profiles: list[Any],
) -> None:
    from precursor.backend.services.agents.mcp_config import oauth_bearer_header

    async with _serve() as provider:
        provider.rotate = True
        provider.refresh_token = "refresh-1"
        profile = _profile(provider, 9009)
        clean_profiles.append(profile)
        user_oauth.register(profile.server, profile)
        await _store_expired(profile, "refresh-1")

        renewed = await oauth_bearer_header(profile.server)
        assert renewed is not None
        assert renewed[0] == {"Authorization": "Bearer good-1"}

        # Revoked: the server still answers initialize, but agents get no dead bearer.
        provider.refresh_token = "revoked"
        await _store_expired(profile, "refresh-2")
        assert await oauth_bearer_header(profile.server) is None


async def test_a_second_user_sign_in_takes_the_port_over(
    clean_profiles: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _serve() as provider:
        first = _profile(provider, 9010)
        second = replace(_profile(provider, 9011), redirect_port=first.redirect_port)
        clean_profiles.extend([first, second])
        shown: list[str] = []

        async def _browser(server: str, _url: str) -> None:
            shown.append(server)  # nobody answers: the sign-in keeps waiting

        async def _until_shown(server: str) -> None:
            for _ in range(300):
                if server in shown:
                    return
                await asyncio.sleep(0.05)
            raise AssertionError(f"{server} never reached the browser")

        monkeypatch.setattr(wp, "publish_mcp_auth_url", _browser)
        abandoned = asyncio.create_task(
            wp.reauthenticate_workiq(profile=first, open_system_browser=False)
        )
        taking_over = asyncio.create_task(asyncio.sleep(0))
        try:
            await _until_shown(first.server)
            # Its window was left open; a click on another server's Sign in wins,
            # and the two never wait on the one loopback together.
            taking_over = asyncio.create_task(
                wp.reauthenticate_workiq(profile=second, open_system_browser=False)
            )
            with pytest.raises(BaseException) as raised:
                await asyncio.wait_for(abandoned, timeout=15)
            assert raised.errisinstance(wp.WorkIQAuthCancelledError)
            await _until_shown(second.server)
        finally:
            wp.cancel_reauthenticate_workiq(second)
            for task in (abandoned, taking_over):
                with contextlib.suppress(BaseException):
                    await task


async def test_overlapping_renewals_present_a_rotating_token_once(
    clean_profiles: list[Any],
) -> None:
    import httpx2

    call = {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "search"}}
    async with _serve() as provider:
        provider.rotate = True
        provider.refresh_token = "refresh-0"
        profile = _profile(provider, 9013)
        clean_profiles.append(profile)
        await _store_expired(profile, "refresh-0")
        holders = [wp.build_oauth_provider(profile=profile) for _ in range(3)]

        async def _use(holder: Any) -> int:
            async with httpx2.AsyncClient(auth=holder) as client:
                return (await client.post(provider.url, json=call)).status_code

        assert await asyncio.gather(*(_use(h) for h in holders)) == [200, 200, 200]

    refreshes = [r for r in provider.token_requests if r["grant_type"] == "refresh_token"]
    assert [r["refresh_token"] for r in refreshes] == ["refresh-0"]


async def test_a_refresh_never_goes_to_another_issuer(clean_profiles: list[Any]) -> None:
    import httpx2

    from precursor.backend.services.mcp.oauth_refresh import AuthorizationServerUnknownError

    call = {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "search"}}
    async with _serve() as provider:
        profile = _profile(provider, 9014)
        clean_profiles.append(profile)
        await _store_expired(profile, "refresh-1")
        # Signed in with another server; this resource now advertises a new one.
        async with SessionLocal() as session:
            session.add(AppSetting(key=profile.issuer_key, value='"https://elsewhere.example"'))
            await session.commit()
        with pytest.raises(AuthorizationServerUnknownError):
            async with httpx2.AsyncClient(auth=wp.build_oauth_provider(profile=profile)) as c:
                await c.post(provider.url, json=call)

    assert provider.token_requests == []


async def test_an_entered_authorization_server_is_pinned(
    clean_profiles: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _serve() as provider:
        provider.as_path = "/realms/work"
        provider.advertised = "https://unreachable.invalid/"  # what the resource says
        profile = replace(_profile(provider, 9015), authorization_server=provider.issuer)
        clean_profiles.append(profile)
        urls = await _sign_in(profile, monkeypatch)

    assert urlsplit(urls[0]).netloc == urlsplit(provider.origin).netloc
    tokens = await wp.DbTokenStorage(profile).get_tokens()
    assert tokens is not None and tokens.access_token == "good-1"
    async with SessionLocal() as session:
        recorded = await session.get(AppSetting, profile.issuer_key)
    assert recorded is not None and json.loads(recorded.value) == provider.issuer


async def test_a_basic_only_server_found_by_the_challenge_gets_basic_auth(
    clean_profiles: list[Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def _down(*_args: Any) -> None:
        return None  # metadata only comes from the 401 branch

    monkeypatch.setattr(wp, "_discover_authorization_server", _down)
    async with _serve() as provider:
        provider.auth_methods = ("client_secret_basic",)
        profile = _profile(provider, 9016)
        clean_profiles.append(profile)
        await _sign_in(profile, monkeypatch)

    exchange = provider.token_requests[0]
    assert "client_secret" not in exchange
    tokens = await wp.DbTokenStorage(profile).get_tokens()
    assert tokens is not None and tokens.access_token == "good-1"


async def test_agents_get_no_expired_token_that_cannot_be_renewed(
    clean_profiles: list[Any],
) -> None:
    from precursor.backend.services.agents.mcp_config import oauth_bearer_header

    async with _serve() as provider:
        profile = _profile(provider, 9017)
        clean_profiles.append(profile)
        user_oauth.register(profile.server, profile)
        await _store_expired(profile, None)  # and no refresh token to renew it

        assert await oauth_bearer_header(profile.server) is None

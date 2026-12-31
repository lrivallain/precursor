"""A user-added MCP server with no client ID: its server registers one (RFC 7591).

Runs on the fake provider of :mod:`tests.test_mcp_user_oauth_flow`, with its
registration endpoint published.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import Iterator
from dataclasses import replace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from mcp.shared.auth import OAuthClientInformationFull, OAuthToken

import precursor.backend.services.mcp.workiq_preview as wp
from precursor.backend.db import SessionLocal
from precursor.backend.main import create_app
from precursor.backend.models import AppSetting, MCPServer
from precursor.backend.services.mcp import auth_trace, oauth_clients, user_oauth
from precursor.backend.services.mcp.client import MCPToolAuthRequired
from precursor.backend.services.mcp.failures import _find_in_exception
from tests.test_mcp_user_oauth_flow import (
    _call_registered,
    _free_port,
    _Provider,
    _serve,
    _sign_in,
    _store_expired,
    clean_profiles,  # noqa: F401  (fixture)
)


def _dcr_profile(provider: _Provider, server_id: int) -> Any:
    row = MCPServer(
        id=server_id,
        name=f"notion-{server_id}",
        transport="streamable_http",
        url=provider.url,
        auth="oauth",
        oauth_client_id=None,
        oauth_client_secret="never-used",
    )
    profile = user_oauth.profile_from_row(row)
    assert profile is not None
    return replace(profile, redirect_port=_free_port())


async def _row(key: str | None) -> str | None:
    assert key is not None
    async with SessionLocal() as session:
        row = await session.get(AppSetting, key)
    return row.value if row is not None else None


def _client_ids(urls: list[str]) -> list[str]:
    return [parse_qs(urlsplit(url).query)["client_id"][0] for url in urls]


async def test_a_sign_in_registers_a_client_and_the_next_one_reuses_it(
    clean_profiles: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _serve() as provider:
        provider.registration = True
        profile = _dcr_profile(provider, 9101)
        clean_profiles.append(profile)
        assert profile.registers_client and profile.client_secret is None

        first = await _sign_in(profile, monkeypatch)
        again = await _sign_in(profile, monkeypatch)

    assert _client_ids(first + again) == ["registered-1", "registered-1"]
    [registration] = provider.registrations
    assert registration["redirect_uris"] == [profile.redirect_uri]
    assert registration["token_endpoint_auth_method"] == "none"
    assert registration["client_name"] == "Precursor"
    # A public client: PKCE, no secret (the one stored on the row is never sent).
    assert all("client_secret" not in r for r in provider.token_requests)
    stored = await oauth_clients.load_registration(profile)
    assert stored is not None and stored.client_id == "registered-1"
    tokens = await wp.DbTokenStorage(profile).get_tokens()
    assert tokens is not None and tokens.access_token == "good-2"


async def test_a_registered_secret_is_used_and_never_logged(
    clean_profiles: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.DEBUG)
    async with _serve() as provider:
        provider.registration = True
        provider.registered_method = "client_secret_post"
        # The metadata lists Basic only: the registration's own method still wins.
        provider.auth_methods = ("client_secret_basic",)
        profile = _dcr_profile(provider, 9102)
        clean_profiles.append(profile)
        await _sign_in(profile, monkeypatch)

        await _store_expired(profile, "refresh-1")
        result = await _call_registered(profile)

    assert result.content[0].text == "found"
    minted = "minted-registered-1"
    assert [(r["grant_type"], r["client_secret"]) for r in provider.token_requests] == [
        ("authorization_code", minted),
        ("refresh_token", minted),
    ]
    # aiosqlite's per-statement DEBUG lines carry stored values; the app pins it to
    # WARNING (logging_config), so they never reach a log.
    logged = [r.getMessage() for r in caplog.records if not r.name.startswith("aiosqlite")]
    assert not [line for line in logged if minted in line]
    assert minted not in json.dumps(auth_trace.snapshot(), default=str)


async def test_no_registration_without_a_published_endpoint(
    clean_profiles: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _serve() as provider:  # registration not offered
        profile = _dcr_profile(provider, 9103)
        clean_profiles.append(profile)
        with pytest.raises(BaseException) as raised:
            await _sign_in(profile, monkeypatch)

    assert _find_in_exception(raised.value, oauth_clients.RegistrationUnavailableError)
    assert not [p for p in provider.paths if p.endswith("/register")]
    assert provider.token_requests == []


async def test_a_background_connection_never_registers(
    clean_profiles: list[Any],  # noqa: F811
) -> None:
    async with _serve() as provider:
        provider.registration = True
        profile = _dcr_profile(provider, 9104)
        clean_profiles.append(profile)
        with pytest.raises(MCPToolAuthRequired):
            await _call_registered(profile)

    assert provider.registrations == []
    assert await oauth_clients.load_registration(profile) is None


async def test_a_registration_the_server_forgot_is_dropped_then_replaced(
    clean_profiles: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _serve() as provider:
        provider.registration = True
        profile = _dcr_profile(provider, 9105)
        clean_profiles.append(profile)
        await _sign_in(profile, monkeypatch)
        provider.clients.clear()  # the authorization server dropped the client

        await _store_expired(profile, "refresh-1")
        with pytest.raises(MCPToolAuthRequired):
            await _call_registered(profile)
        assert await _row(profile.client_key) is None
        assert await _row(profile.tokens_key) is None

        urls = await _sign_in(profile, monkeypatch)

    assert _client_ids(urls) == ["registered-2"]


async def test_a_new_registration_drops_the_previous_clients_tokens(
    clean_profiles: list[Any],  # noqa: F811
) -> None:
    profile = _dcr_profile(_Provider(origin="http://127.0.0.1:9"), 9106)
    clean_profiles.append(profile)
    storage = wp.DbTokenStorage(profile)

    def client(client_id: str) -> OAuthClientInformationFull:
        return OAuthClientInformationFull(client_id=client_id, redirect_uris=[profile.redirect_uri])

    await storage.set_client_info(client("a"))
    await storage.set_tokens(OAuthToken(access_token="for-a", token_type="Bearer"))
    await storage.set_client_info(client("a"))  # the same client again: tokens stay
    assert await storage.get_tokens() is not None
    await storage.set_client_info(client("b"))
    assert await storage.get_tokens() is None
    info = await storage.get_client_info()
    assert info is not None and info.client_id == "b"


async def test_the_registration_asks_for_the_configured_scopes(
    clean_profiles: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _serve() as provider:
        provider.registration = True
        profile = replace(_dcr_profile(provider, 9107), scopes="notes.read openid")
        clean_profiles.append(profile)
        await _sign_in(profile, monkeypatch)
        # The configured scopes grow: the registration no longer covers them.
        wider = replace(profile, scopes="notes.read notes.write openid")
        assert await oauth_clients.load_registration(wider, for_new_grant=True) is None
        # Cleared scopes ask for what's advertised: more than was registered.
        cleared = replace(profile, scopes=None)
        assert await oauth_clients.load_registration(cleared, for_new_grant=True) is None
        assert await oauth_clients.load_registration(profile, for_new_grant=True) is not None
        urls = await _sign_in(wider, monkeypatch)

    assert [r["scope"] for r in provider.registrations] == [
        "notes.read openid",
        "notes.read notes.write openid",
    ]
    assert _client_ids(urls) == ["registered-2"]


async def test_a_registration_the_server_narrowed_keeps_renewing(
    clean_profiles: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _serve() as provider:
        provider.registration = True
        # Granted less than asked, and the redirect URI written its own way.
        provider.registered_overrides = {
            "scope": "notes.read",
            "redirect_uris": ["http://127.0.0.1:1/callback"],
        }
        profile = replace(_dcr_profile(provider, 9111), scopes="notes.read openid")
        clean_profiles.append(profile)
        await _sign_in(profile, monkeypatch)

        await _store_expired(profile, "refresh-1")
        result = await _call_registered(profile)

    assert result.content[0].text == "found"
    assert len(provider.registrations) == 1
    assert [r["grant_type"] for r in provider.token_requests][-1] == "refresh_token"


async def test_tokens_keep_renewing_with_a_registration_a_sign_in_would_replace(
    clean_profiles: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _serve() as provider:
        provider.registration = True
        profile = replace(_dcr_profile(provider, 9112), scopes="notes.read")
        clean_profiles.append(profile)
        await _sign_in(profile, monkeypatch)
        wider = replace(profile, scopes="notes.read notes.write")
        await _store_expired(wider, "refresh-1")
        result = await _call_registered(wider)

    assert result.content[0].text == "found"
    assert len(provider.registrations) == 1
    refresh = provider.token_requests[-1]
    assert (refresh["grant_type"], refresh["client_id"]) == ("refresh_token", "registered-1")


async def test_tokens_of_a_replaced_client_are_never_stored(
    clean_profiles: list[Any],  # noqa: F811
) -> None:
    profile = _dcr_profile(_Provider(origin="http://127.0.0.1:9"), 9113)
    clean_profiles.append(profile)
    old = OAuthClientInformationFull(client_id="old", redirect_uris=[profile.redirect_uri])
    new = OAuthClientInformationFull(client_id="new", redirect_uris=[profile.redirect_uri])
    holder = wp.DbTokenStorage(profile)
    await holder.set_client_info(old)  # a renewal starts with "old"...
    signin = wp.DbTokenStorage(profile)
    await signin.set_client_info(new)  # ...a sign-in registers "new" meanwhile
    await signin.set_tokens(OAuthToken(access_token="for-new", token_type="Bearer"))

    await holder.set_tokens(OAuthToken(access_token="for-old", token_type="Bearer"))

    tokens = await signin.get_tokens()
    assert tokens is not None and tokens.access_token == "for-new"


async def test_a_registration_for_another_redirect_uri_is_not_reused(
    clean_profiles: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _serve() as provider:
        provider.registration = True
        profile = _dcr_profile(provider, 9108)
        clean_profiles.append(profile)
        await _sign_in(profile, monkeypatch)
        moved = replace(profile, redirect_port=_free_port())  # the port setting changed
        urls = await _sign_in(moved, monkeypatch)

    assert _client_ids(urls) == ["registered-2"]
    assert provider.registrations[1]["redirect_uris"] == [moved.redirect_uri]


async def test_a_stale_holder_never_drops_a_newer_registration(
    clean_profiles: list[Any],  # noqa: F811
) -> None:
    import httpx2

    profile = _dcr_profile(_Provider(origin="http://127.0.0.1:9"), 9109)
    clean_profiles.append(profile)
    storage = wp.DbTokenStorage(profile)
    old = OAuthClientInformationFull(client_id="old", redirect_uris=[profile.redirect_uri])
    new = OAuthClientInformationFull(client_id="new", redirect_uris=[profile.redirect_uri])
    await storage.set_client_info(new)
    await storage.set_tokens(OAuthToken(access_token="for-new", token_type="Bearer"))

    holder = wp.build_oauth_provider(profile=profile)
    holder.context.client_info = old  # loaded before a sign-in registered "new"
    holder.context.current_tokens = OAuthToken(access_token="for-old", token_type="Bearer")
    refused = httpx2.Response(401, json={"error": "invalid_client"})
    await holder._handle_refresh_response(refused)

    info = await storage.get_client_info()
    assert info is not None and info.client_id == "new"
    assert await storage.get_tokens() is not None
    # Adopting the newer tokens brings their client along.
    holder.context.current_tokens = OAuthToken(access_token="for-old", token_type="Bearer")
    assert await holder._adopt_newer_stored_tokens()
    assert holder.context.client_info is not None
    assert holder.context.client_info.client_id == "new"


def test_no_registration_with_another_authorization_server_than_entered() -> None:
    import httpx2
    from mcp.shared.auth import OAuthMetadata

    profile = _dcr_profile(_Provider(origin="http://127.0.0.1:9"), 9110)
    provider = wp.build_oauth_provider(profile=profile, interactive=True)
    provider.context.oauth_metadata = OAuthMetadata.model_validate(
        {
            "issuer": "https://elsewhere.example",
            "authorization_endpoint": "https://elsewhere.example/authorize",
            "token_endpoint": "https://elsewhere.example/token",
            "registration_endpoint": "https://elsewhere.example/register",
        }
    )
    original = httpx2.Request("POST", profile.url)
    register = httpx2.Request("POST", "https://elsewhere.example/register", json={})

    def check(pinned: str | None) -> httpx2.Request:
        return oauth_clients.check_registration_request(
            replace(profile, authorization_server=pinned),
            provider.context,
            register,
            original,
            purpose="interactive",
        )

    assert check(None) is register
    assert check("https://elsewhere.example/") is register
    with pytest.raises(oauth_clients.RegistrationUnavailableError, match="pinned"):
        check("https://pinned.example")


@pytest.fixture
def api() -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        yield c


async def _store_registration(name: str, secret: str) -> Any:
    profile = user_oauth.profile_of(name)
    assert profile is not None
    client = OAuthClientInformationFull(
        client_id="registered-x",
        client_secret=secret,
        redirect_uris=[profile.redirect_uri],
        token_endpoint_auth_method="client_secret_post",
    )
    await oauth_clients.store_registration(profile, client)
    return profile


def test_oauth_without_a_client_id_keeps_its_registration_private(api: TestClient) -> None:
    body = {
        "name": f"dcr-{uuid.uuid4().hex[:8]}",
        "transport": "streamable_http",
        "url": "https://mcp.notion.example/mcp",
        "auth": "oauth",
        "oauth_client_secret": "typed-by-mistake",
    }
    created = api.post("/api/mcp/servers/user", json=body)
    assert created.status_code == 201, created.text
    data = created.json()
    assert (data["oauth_client_id"], data["oauth_client_secret_set"]) == (None, False)
    secret = "minted-secret-of-the-registration"
    registered = asyncio.run(_store_registration(data["name"], secret))
    assert asyncio.run(_row(registered.client_key)) is not None

    for path in ("/api/mcp/servers", "/api/settings"):
        resp = api.get(path)
        assert resp.status_code == 200 and secret not in resp.text

    # Entering a client ID drops the registration: another key, nothing reused.
    api.patch(f"/api/mcp/servers/user/{data['id']}", json={"oauth_client_id": "entered"})
    entered = user_oauth.profile_of(data["name"])
    assert entered is not None and entered.client_key is None
    assert entered.tokens_key != registered.tokens_key
    assert asyncio.run(_row(registered.client_key)) is None

    # Back to registration, then delete: the new registration goes with the server.
    api.patch(f"/api/mcp/servers/user/{data['id']}", json={"oauth_client_id": ""})
    again = asyncio.run(_store_registration(data["name"], secret))
    api.delete(f"/api/mcp/servers/user/{data['id']}")
    assert asyncio.run(_row(again.client_key)) is None

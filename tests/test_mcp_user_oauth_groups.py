"""User OAuth servers sharing one sign-in (#731, part 3)."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator
from dataclasses import replace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient

import precursor.backend.services.mcp.workiq_preview as wp
from precursor.backend.db import SessionLocal
from precursor.backend.main import create_app
from precursor.backend.models import AppSetting, MCPServer
from precursor.backend.services.mcp import oauth_groups, oauth_registry, user_oauth
from tests.test_mcp_user_oauth_flow import (
    SECRET,
    _call_registered,
    _free_port,
    _serve,
    _sign_in,
    clean_profiles,  # noqa: F401  (fixture)
)

AS = "https://accounts.example.com"


def _row(server_id: int, **fields: Any) -> MCPServer:
    values: dict[str, Any] = {
        "name": f"s{server_id}",
        "transport": "streamable_http",
        "url": f"https://mcp{server_id}.example/mcp",
        "auth": "oauth",
        "oauth_client_id": "client-1",
        "oauth_authorization_server": AS,
        **fields,
    }
    return MCPServer(id=server_id, **values)


def test_servers_share_a_sign_in_by_client_and_entered_authorization_server() -> None:
    rows = [
        _row(1, oauth_scopes="gmail.read"),
        _row(2, oauth_scopes="drive.read openid", oauth_client_secret=SECRET),
        _row(3, oauth_authorization_server=None),  # no server entered: its own
        _row(4, oauth_client_id="other", oauth_scopes="cal.read", oauth_credential="1"),
        _row(5, oauth_credential="own"),
        _row(6, oauth_client_id=None),  # registers its own client
        _row(7, oauth_credential="8"),  # a loop (the API refuses one): links ignored
        _row(8, oauth_credential="7"),
        _row(9, auth="none"),
    ]
    profiles = oauth_groups.resolve(rows)

    shared = profiles["s1"]
    assert shared.tokens_key.startswith("mcp_oauth:shared:")
    assert {profiles[n].tokens_key for n in ("s1", "s2", "s4", "s7", "s8")} == {shared.tokens_key}
    # Their scopes together, the secret one of them has, each its own URL.
    assert shared.scopes == "gmail.read drive.read openid cal.read"
    assert profiles["s2"].scopes == shared.scopes
    assert shared.client_secret == SECRET
    assert profiles["s4"].client_id == "client-1"  # the server it follows signs it in
    assert (profiles["s1"].url, profiles["s4"].url) == (rows[0].url, rows[3].url)
    own_keys = {profiles[n].tokens_key for n in ("s3", "s5", "s6")}
    assert len(own_keys) == 3 and shared.tokens_key not in own_keys
    assert "s9" not in profiles


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        yield c


def _create(client: TestClient, **fields: Any) -> Any:
    body = {
        "name": f"g-{uuid.uuid4().hex[:8]}",
        "transport": "streamable_http",
        "url": "https://gmailmcp.example.com/mcp/v1",
        "auth": "oauth",
        "oauth_client_id": f"client-{uuid.uuid4().hex[:6]}",
        "oauth_authorization_server": AS,
        **fields,
    }
    resp = client.post("/api/mcp/servers/user", json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _value(key: str) -> str | None:
    async with SessionLocal() as session:
        row = await session.get(AppSetting, key)
    return row.value if row is not None else None


async def _store(key: str, value: str) -> None:
    async with SessionLocal() as session:
        session.add(AppSetting(key=key, value=value))
        await session.commit()


async def _own_tokens_key(server_id: int) -> str:
    async with SessionLocal() as session:
        row = await session.get(MCPServer, server_id)
        assert row is not None
        return user_oauth.credential_keys(row)[0]


def test_a_shared_sign_in_adopts_an_own_one_and_lives_while_a_server_uses_it(
    client: TestClient,
) -> None:
    first = _create(client)
    shared_key = first["auth_family"]
    assert shared_key.startswith("mcp_oauth:shared:")
    # An earlier build stored this server's sign-in under its own keys.
    own_key = asyncio.run(_own_tokens_key(first["id"]))
    asyncio.run(_store(own_key, json.dumps({"access_token": "signed-in"})))

    second = _create(client, oauth_client_id=first["oauth_client_id"])
    assert second["auth_family"] == shared_key
    assert asyncio.run(_value(own_key)) is None
    assert json.loads(asyncio.run(_value(shared_key)) or "{}")["access_token"] == "signed-in"
    listed = {s["name"]: s for s in client.get("/api/mcp/servers?probe=false").json()}
    assert listed[first["name"]]["auth_family"] == listed[second["name"]]["auth_family"]

    client.delete(f"/api/mcp/servers/user/{first['id']}")
    assert asyncio.run(_value(shared_key)) is not None  # the second still uses it
    client.delete(f"/api/mcp/servers/user/{second['id']}")
    assert asyncio.run(_value(shared_key)) is None


def test_same_sign_in_as_is_checked_and_released_with_its_server(client: TestClient) -> None:
    leader = _create(client)
    follower = _create(client, oauth_credential=leader["id"])
    assert follower["oauth_credential"] == leader["id"]
    assert follower["auth_family"] == leader["auth_family"]
    plain = client.post(
        "/api/mcp/servers/user",
        json={"name": f"p-{uuid.uuid4().hex[:6]}", "transport": "streamable_http",
              "url": "https://x.example/mcp"},
    ).json()  # fmt: skip

    url = f"/api/mcp/servers/user/{follower['id']}"
    for target in (follower["id"], 999_999, plain["id"]):
        assert client.patch(url, json={"oauth_credential": target}).status_code == 422
    loop = client.patch(
        f"/api/mcp/servers/user/{leader['id']}", json={"oauth_credential": follower["id"]}
    )
    assert loop.status_code == 422, loop.text
    own = client.patch(url, json={"oauth_credential": "own"}).json()
    assert own["oauth_credential"] == "own" and own["auth_family"] != leader["auth_family"]
    client.patch(url, json={"oauth_credential": leader["id"]})

    client.delete(f"/api/mcp/servers/user/{leader['id']}")
    after = client.get("/api/mcp/servers?probe=false").json()
    assert next(s for s in after if s["name"] == follower["name"])["oauth_credential"] == "auto"
    for server in (follower, plain):
        client.delete(f"/api/mcp/servers/user/{server['id']}")


def test_a_link_is_dropped_when_its_server_can_no_longer_be_followed(
    client: TestClient,
) -> None:
    leader = _create(client)
    follower = _create(client, oauth_credential=leader["id"])
    no_server = _create(client, oauth_authorization_server=None)
    url = f"/api/mcp/servers/user/{follower['id']}"
    # Only a server with its authorization server entered, and following no one.
    assert client.patch(url, json={"oauth_credential": no_server["id"]}).status_code == 422
    for bad in (0, -1, True):
        assert client.patch(url, json={"oauth_credential": bad}).status_code == 422

    client.patch(f"/api/mcp/servers/user/{leader['id']}", json={"auth": "none"})
    listed = {s["name"]: s for s in client.get("/api/mcp/servers?probe=false").json()}
    assert listed[follower["name"]]["oauth_credential"] == "auto"
    # Its other edits go through: the dropped link is not checked again.
    assert client.patch(url, json={"oauth_scopes": "a.read"}).status_code == 200
    for server in (leader, follower, no_server):
        client.delete(f"/api/mcp/servers/user/{server['id']}")


async def test_startup_adopts_two_earlier_sign_ins_into_one(
    client: TestClient,
) -> None:
    from precursor.backend.services.mcp.user_servers import hydrate_user_entries

    first = _create(client)
    second = _create(client, oauth_client_id=first["oauth_client_id"])
    shared_key = first["auth_family"]
    # As an earlier build left them: each signed in under its own keys, the
    # shared one empty, a login hint left over from a sign-out.
    async with SessionLocal() as session:
        await session.execute(
            AppSetting.__table__.delete().where(AppSetting.key == shared_key)  # type: ignore[attr-defined]
        )
        await session.commit()
    for server in (first, second):
        key = await _own_tokens_key(server["id"])
        await _store(key, json.dumps({"access_token": f"for-{server['id']}"}))
    await _store(shared_key.replace(":tokens", ":login_hint"), json.dumps("someone"))

    await hydrate_user_entries()

    adopted = json.loads(await _value(shared_key) or "{}")
    assert adopted["access_token"] in {f"for-{first['id']}", f"for-{second['id']}"}
    for server in (first, second):
        assert await _value(await _own_tokens_key(server["id"])) is None
        client.delete(f"/api/mcp/servers/user/{server['id']}")


async def test_reconcile_never_touches_a_builtin_sign_in() -> None:
    from precursor.backend.services.mcp.agent365 import AGENT365_TOKENS_KEY

    await _store(wp.PREVIEW_PROFILE.tokens_key + "-probe", "null")
    await _store(AGENT365_TOKENS_KEY + "-probe", "null")
    builtins = {"workiq": wp.PREVIEW_PROFILE}
    async with SessionLocal() as session:
        await oauth_groups.reconcile(session, builtins)
        await session.commit()
    assert await _value(wp.PREVIEW_PROFILE.tokens_key + "-probe") == "null"
    assert await _value(AGENT365_TOKENS_KEY + "-probe") == "null"


def test_scopes_a_sign_in_lacks_ask_for_it_again(client: TestClient) -> None:
    from precursor.backend.services.mcp.client import get_mcp_client_manager

    first = _create(client, oauth_scopes="gmail.read")
    key = first["auth_family"]
    asyncio.run(
        _store(
            key, json.dumps({"access_token": "x", "token_type": "Bearer", "scope": "gmail.read"})
        )
    )
    second = _create(client, oauth_client_id=first["oauth_client_id"], oauth_scopes="drive.read")
    manager = get_mcp_client_manager()
    entry = manager.get(first["name"])
    assert entry is not None and entry.state == "needs_auth"
    # One prompt for the group (the new server's first connect gets the same flag).
    assert manager.auth_blocked_servers([first["name"], second["name"]]) == [first["name"]]
    for server in (first, second):
        client.delete(f"/api/mcp/servers/user/{server['id']}")


async def test_a_new_secret_retires_every_session_of_the_group(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from precursor.backend.services.mcp.client import get_mcp_client_manager

    first = _create(client, oauth_client_secret="old-secret")
    second = _create(client, oauth_client_id=first["oauth_client_id"], oauth_scopes="x")
    manager = get_mcp_client_manager()
    retired: list[str] = []

    async def _retire(name: str) -> None:
        retired.append(name)

    monkeypatch.setattr(manager, "retire_worker", _retire)
    client.patch(f"/api/mcp/servers/user/{second['id']}", json={"oauth_scopes": "x y"})
    assert first["name"] not in retired  # scopes alone: sessions stay
    client.patch(f"/api/mcp/servers/user/{first['id']}", json={"oauth_client_secret": "new"})
    assert second["name"] in retired  # it would refresh with the old secret
    for server in (first, second):
        client.delete(f"/api/mcp/servers/user/{server['id']}")


def test_a_secret_holds_for_the_whole_sign_in(client: TestClient) -> None:
    first = _create(client, oauth_client_secret="first-secret")
    second = _create(client, oauth_client_id=first["oauth_client_id"])
    assert user_oauth.profile_of(second["name"]).client_secret == "first-secret"  # type: ignore[union-attr]

    # A rotation on any member is the group's, never shadowed by an old copy.
    client.patch(f"/api/mcp/servers/user/{second['id']}", json={"oauth_client_secret": "rotated"})
    for server in (first, second):
        assert user_oauth.profile_of(server["name"]).client_secret == "rotated"  # type: ignore[union-attr]

    # The member holding it goes: the others keep renewing with it.
    third = _create(client, oauth_client_id=first["oauth_client_id"])
    client.delete(f"/api/mcp/servers/user/{first['id']}")
    client.delete(f"/api/mcp/servers/user/{second['id']}")
    assert user_oauth.profile_of(third["name"]).client_secret == "rotated"  # type: ignore[union-attr]
    client.delete(f"/api/mcp/servers/user/{third['id']}")


async def test_startup_asks_again_for_scopes_a_stored_sign_in_lacks(
    client: TestClient,
) -> None:
    from precursor.backend.services.mcp.client import get_mcp_client_manager
    from precursor.backend.services.mcp.user_servers import hydrate_user_entries

    first = _create(client, oauth_scopes="gmail.read")
    token = {"access_token": "x", "token_type": "Bearer", "scope": "gmail.read"}
    await _store(first["auth_family"], json.dumps(token))
    async with SessionLocal() as session:  # scopes added, then a restart
        row = await session.get(MCPServer, first["id"])
        assert row is not None
        row.oauth_scopes = "gmail.read drive.read"
        await session.commit()

    await hydrate_user_entries()

    entry = get_mcp_client_manager().get(first["name"])
    assert entry is not None and entry.state == "needs_auth"
    client.delete(f"/api/mcp/servers/user/{first['id']}")


async def test_the_auth_required_event_names_the_shared_sign_in(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from precursor.backend.services import events

    seen: list[Any] = []

    async def _publish(event: Any) -> None:
        seen.append(event)

    monkeypatch.setattr(events._bus, "publish", _publish)
    monkeypatch.setattr(oauth_registry, "credential_key", lambda name: f"family-of-{name}")
    await events.publish_mcp_auth_required("gmail", "Sign in.")
    assert seen[0]["auth_family"] == "family-of-gmail"


async def test_one_sign_in_serves_every_server_sharing_it(
    clean_profiles: list[Any],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _serve() as provider:
        rows = [
            _row(9201, url=provider.url, oauth_scopes="gmail.read", oauth_client_secret=SECRET,
                 oauth_authorization_server=provider.issuer),
            _row(9202, url=provider.url, oauth_scopes="drive.read",
                 oauth_authorization_server=provider.issuer),
        ]  # fmt: skip
        resolved = oauth_groups.resolve(rows)
        port = _free_port()
        gmail, drive = (replace(resolved[r.name], redirect_port=port) for r in rows)
        clean_profiles.extend([gmail, drive])

        urls = await _sign_in(gmail, monkeypatch)
        result = await _call_registered(drive)  # no sign-in of its own

    assert result.content[0].text == "found"
    assert parse_qs(urlsplit(urls[0]).query)["scope"] == ["gmail.read drive.read"]
    assert [r["grant_type"] for r in provider.token_requests] == ["authorization_code"]
    tokens = await wp.DbTokenStorage(drive).get_tokens()
    assert tokens is not None and tokens.access_token == "good-1"

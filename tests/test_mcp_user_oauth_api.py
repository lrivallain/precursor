"""Adding, editing and removing a user MCP server that signs in with OAuth."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from precursor.backend.db import SessionLocal
from precursor.backend.main import create_app
from precursor.backend.models import AppSetting
from precursor.backend.services.mcp import oauth_registry, user_oauth
from precursor.backend.services.mcp.client import get_mcp_client_manager
from precursor.backend.services.mcp.oauth_profile import OAuthProfile
from precursor.backend.services.mcp.workiq_preview import (
    OAUTH_TOKENS_KEY,
    _augment_authorization_url,
)

SERVER_URL = "https://gmailmcp.example.com/mcp/v1"
SECRET = "top-secret-value"


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app()) as c:
        yield c


def _create(client: TestClient, **fields: Any) -> Any:
    body = {
        "name": f"oauth-{uuid.uuid4().hex[:8]}",
        "transport": "streamable_http",
        "url": SERVER_URL,
        "auth": "oauth",
        "oauth_client_id": "client-1",
        "oauth_client_secret": SECRET,
        "oauth_scopes": "a.read b.write",
        "oauth_auth_params": {"access_type": "offline", "prompt": "consent"},
        **fields,
    }
    return client.post("/api/mcp/servers/user", json=body)


async def _store(key: str, value: str) -> None:
    async with SessionLocal() as session:
        session.add(AppSetting(key=key, value=value))
        await session.commit()


async def _exists(key: str) -> bool:
    async with SessionLocal() as session:
        return await session.get(AppSetting, key) is not None


def test_create_registers_the_profile_and_never_returns_the_secret(client: TestClient) -> None:
    resp = _create(client)
    assert resp.status_code == 201, resp.text
    data = resp.json()
    assert SECRET not in resp.text
    assert data["auth"] == "oauth"
    assert data["oauth"] is True
    assert data["oauth_client_id"] == "client-1"
    assert data["oauth_client_secret_set"] is True
    assert data["oauth_scopes"] == "a.read b.write"
    assert data["oauth_auth_params"] == {"access_type": "offline", "prompt": "consent"}

    profile = user_oauth.profile_of(data["name"])
    assert profile is not None
    assert profile.client_secret == SECRET
    assert SECRET not in repr(profile)
    assert oauth_registry.is_oauth_server(data["name"])
    key = oauth_registry.credential_key(data["name"])
    assert key.startswith(f"mcp_oauth:{data['id']}:") and key.endswith(":tokens")
    assert asyncio.run(oauth_registry.profile_for_server(data["name"])) == profile

    listed = client.get("/api/mcp/servers?probe=false")
    assert SECRET not in listed.text
    client.delete(f"/api/mcp/servers/user/{data['id']}")
    assert user_oauth.profile_of(data["name"]) is None
    assert not oauth_registry.is_oauth_server(data["name"])


def test_secret_is_kept_when_omitted_and_cleared_when_empty(client: TestClient) -> None:
    data = _create(client).json()
    resp = client.patch(f"/api/mcp/servers/user/{data['id']}", json={"oauth_scopes": "a.read"})
    assert resp.json()["oauth_client_secret_set"] is True
    assert user_oauth.profile_of(data["name"]).client_secret == SECRET  # type: ignore[union-attr]

    resp = client.patch(f"/api/mcp/servers/user/{data['id']}", json={"oauth_client_secret": ""})
    assert resp.json()["oauth_client_secret_set"] is False
    assert user_oauth.profile_of(data["name"]).client_secret is None  # type: ignore[union-attr]
    client.delete(f"/api/mcp/servers/user/{data['id']}")


def test_leaving_oauth_clears_its_fields(client: TestClient) -> None:
    data = _create(client).json()
    resp = client.patch(f"/api/mcp/servers/user/{data['id']}", json={"auth": "none"})
    body = resp.json()
    assert (body["oauth_client_id"], body["oauth_client_secret_set"]) == (None, False)
    assert user_oauth.profile_of(data["name"]) is None
    assert get_mcp_client_manager().get(data["name"]).auth_provider is None  # type: ignore[union-attr]
    client.delete(f"/api/mcp/servers/user/{data['id']}")


@pytest.mark.parametrize(
    ("fields", "status"),
    [
        ({"oauth_auth_params": {"redirect_uri": "https://evil.example"}}, 422),
        ({"oauth_auth_params": {"client_id": "other"}}, 422),
        ({"oauth_auth_params": {"bad key": "x"}}, 422),
        ({"oauth_auth_params": {"hint": "line\nbreak"}}, 422),
        ({"oauth_scopes": 'a "quoted"'}, 422),
        ({"oauth_authorization_server": "http://accounts.example.com"}, 422),
        ({"oauth_authorization_server": "ftp://accounts.example.com"}, 422),
    ],
)
def test_invalid_oauth_settings_are_refused(
    client: TestClient, fields: dict[str, Any], status: int
) -> None:
    resp = _create(client, **fields)
    assert resp.status_code == status, resp.text


def test_a_loopback_authorization_server_may_be_http(client: TestClient) -> None:
    resp = _create(client, oauth_authorization_server="http://127.0.0.1:9000")
    assert resp.status_code == 201, resp.text
    client.delete(f"/api/mcp/servers/user/{resp.json()['id']}")


def test_stdio_server_never_uses_oauth(client: TestClient) -> None:
    resp = _create(client, transport="stdio", url=None, command="echo")
    assert resp.status_code == 201, resp.text
    assert resp.json()["auth"] == "none"
    assert resp.json()["oauth_client_id"] is None
    client.delete(f"/api/mcp/servers/user/{resp.json()['id']}")


def test_credential_is_forgotten_when_the_client_changes_and_on_delete(
    client: TestClient,
) -> None:
    data = _create(client).json()
    tokens_key = oauth_registry.credential_key(data["name"])
    asyncio.run(_store(tokens_key, json.dumps({"access_token": "x"})))
    asyncio.run(_store(OAUTH_TOKENS_KEY + "-sentinel", "null"))

    # Scopes alone keep the sign-in; a new client does not.
    client.patch(f"/api/mcp/servers/user/{data['id']}", json={"oauth_scopes": "a.read"})
    assert oauth_registry.credential_key(data["name"]) == tokens_key
    assert asyncio.run(_exists(tokens_key))
    client.patch(f"/api/mcp/servers/user/{data['id']}", json={"oauth_client_id": "client-2"})
    assert not asyncio.run(_exists(tokens_key))
    # Its tokens live under another key: a late write for the old client is never read.
    new_key = oauth_registry.credential_key(data["name"])
    assert new_key != tokens_key

    # The new client got no secret: the old one is never sent to it.
    assert user_oauth.profile_of(data["name"]).client_secret is None  # type: ignore[union-attr]
    asyncio.run(_store(new_key, json.dumps({"access_token": "y"})))
    client.delete(f"/api/mcp/servers/user/{data['id']}")
    assert not asyncio.run(_exists(new_key))
    # Nothing outside the server's own rows goes with it.
    assert asyncio.run(_exists(OAUTH_TOKENS_KEY + "-sentinel"))


def test_rename_moves_the_profile(client: TestClient) -> None:
    data = _create(client).json()
    new_name = f"renamed-{uuid.uuid4().hex[:6]}"
    client.patch(f"/api/mcp/servers/user/{data['id']}", json={"name": new_name})
    assert user_oauth.profile_of(data["name"]) is None
    assert user_oauth.profile_of(new_name) is not None
    client.delete(f"/api/mcp/servers/user/{data['id']}")


def test_redirect_uri_route(client: TestClient) -> None:
    resp = client.get("/api/mcp/oauth/redirect-uri")
    assert resp.json() == {"redirect_uri": "http://localhost:12810/callback"}


def test_sign_in_route_refuses_a_server_without_oauth(client: TestClient) -> None:
    resp = _create(client, auth="none")
    resp = client.post(f"/api/mcp/servers/{resp.json()['name']}/reauthenticate")
    assert resp.status_code == 400
    assert "does not use Precursor's browser sign-in" in resp.text


def test_hands_free_passes_are_not_offered_to_user_servers(client: TestClient) -> None:
    data = _create(client).json()
    resp = client.post(f"/api/mcp/servers/{data['name']}/reauthenticate?auto=true")
    assert resp.status_code == 200, resp.text
    assert resp.json()["interaction_required"] is True
    assert resp.json()["id"] == data["id"]  # the user server's own fields, not a built-in's
    client.delete(f"/api/mcp/servers/user/{data['id']}")


def test_entra_rules_stay_on_the_builtin_profiles_only() -> None:
    sdk_url = "https://login.example/authorize?scope=api%3A%2F%2Fx%2F.default&prompt=consent"
    entra = _augment_authorization_url(sdk_url, login_hint=None, prompt=None)
    assert "offline_access" in entra
    assert "prompt" not in entra

    data = OAuthProfile(
        server="g",
        label="g",
        url=SERVER_URL,
        client_id="c",
        redirect_port=1,
        client_name="x",
        tokens_key="t",
        issued_at_key="i",
        login_hint_key="h",
        entra=False,
        scopes="openid email",
        auth_params=(("access_type", "offline"), ("state", "hijack")),
    )
    url = _augment_authorization_url(
        sdk_url + "&state=s1", login_hint=None, prompt=None, profile=data
    )
    assert "offline_access" not in url
    assert "prompt=consent" in url
    assert "scope=openid+email" in url
    assert "access_type=offline" in url
    assert "state=s1" in url  # a reserved parameter is never replaced


def test_a_new_secret_given_with_a_new_client_is_kept(client: TestClient) -> None:
    data = _create(client).json()
    resp = client.patch(
        f"/api/mcp/servers/user/{data['id']}",
        json={"oauth_client_id": "client-2", "oauth_client_secret": "second-secret"},
    )
    assert resp.json()["oauth_client_secret_set"] is True
    assert user_oauth.profile_of(data["name"]).client_secret == "second-secret"  # type: ignore[union-attr]
    client.delete(f"/api/mcp/servers/user/{data['id']}")


def test_oauth_migration_round_trips(tmp_path: Any) -> None:
    import os
    import subprocess
    import sys
    from pathlib import Path

    import sqlalchemy as sa

    db = tmp_path / "m.db"
    env = {**os.environ, "PRECURSOR_DATABASE_URL": f"sqlite+aiosqlite:///{db.as_posix()}"}
    root = Path(__file__).resolve().parents[1]

    def alembic(*args: str) -> None:
        done = subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=root,
            env=env,
            capture_output=True,
            text=True,
        )
        assert done.returncode == 0, done.stderr

    def columns() -> set[str]:
        engine = sa.create_engine(f"sqlite:///{db.as_posix()}")
        try:
            with engine.connect() as conn:
                return {r[1] for r in conn.execute(sa.text("PRAGMA table_info(mcp_servers)"))}
        finally:
            engine.dispose()

    oauth = {
        "oauth_client_id",
        "oauth_client_secret",
        "oauth_scopes",
        "oauth_auth_params_json",
        "oauth_authorization_server",
    }
    alembic("upgrade", "e1f3a5c7b9d2")
    assert oauth <= columns()
    alembic("downgrade", "-1")
    assert not oauth & columns()
    alembic("upgrade", "e1f3a5c7b9d2")
    assert oauth <= columns()
    # Part 3: the sign-in a server shares.
    alembic("upgrade", "a7c2e4f6b8d1")
    assert "oauth_credential" in columns()
    alembic("downgrade", "-1")
    assert "oauth_credential" not in columns() and oauth <= columns()


def test_sign_in_route_resolves_and_reinstalls_a_user_server(client: TestClient) -> None:
    from precursor.backend.routers.mcp import _install_fresh_provider, _signin_profile

    data = _create(client).json()
    manager = get_mcp_client_manager()
    before = manager.get(data["name"]).auth_provider  # type: ignore[union-attr]

    manager.mark_auth_required(data["name"])  # the lapse that called for the sign-in

    async def _run() -> Any:
        profile = await _signin_profile(data["name"])
        async with SessionLocal() as session:
            await _install_fresh_provider(manager, profile, session)
        return profile

    profile = asyncio.run(_run())
    assert profile == user_oauth.profile_of(data["name"])
    after = manager.get(data["name"]).auth_provider  # type: ignore[union-attr]
    assert after is not None and after is not before  # reads the tokens just stored
    assert not manager.is_auth_short_circuited(data["name"])  # the probe connects for real
    client.delete(f"/api/mcp/servers/user/{data['id']}")


def test_a_new_server_never_inherits_a_deleted_ones_sign_in(client: TestClient) -> None:
    first = _create(client).json()
    old_key = oauth_registry.credential_key(first["name"])
    client.delete(f"/api/mcp/servers/user/{first['id']}")
    # A sign-in still running for it writes its tokens after the delete.
    asyncio.run(_store(old_key, json.dumps({"access_token": "late"})))

    second = _create(client).json()
    assert oauth_registry.credential_key(second["name"]) != old_key
    client.delete(f"/api/mcp/servers/user/{second['id']}")


def test_migrations_have_a_single_head() -> None:
    from pathlib import Path

    from alembic.config import Config
    from alembic.script import ScriptDirectory

    root = Path(__file__).resolve().parents[1]
    config = Config(str(root / "alembic.ini"))
    config.set_main_option("script_location", str(root / "precursor" / "backend" / "alembic"))
    # Two heads would stop the app at startup (``alembic upgrade head``).
    assert len(ScriptDirectory.from_config(config).get_heads()) == 1

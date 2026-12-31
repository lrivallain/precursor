"""Request and response shapes for user-defined MCP servers."""

from __future__ import annotations

import re
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, StrictInt, field_validator

from precursor.backend.services.mcp.oauth_profile import RESERVED_AUTH_PARAMS

# "none": static headers only. "azure_cli": an Entra bearer token minted by the
# user's Azure CLI sign-in (``az account get-access-token``). "oauth": Precursor's
# browser sign-in with the client the user registered with the provider.
MCPServerAuth = Literal["none", "azure_cli", "oauth"]

_NAME_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")


def _normalize_name(v: str) -> str:
    v = v.strip().lower()
    if not _NAME_RE.match(v):
        raise ValueError(
            "name must start with a letter and contain only lowercase letters, "
            "digits, or hyphens (max 64 chars)"
        )
    return v


# RFC 6749 §3.3: a scope token is printable ASCII without space, ``"`` or ``\``.
_SCOPE_TOKEN_RE = re.compile(r"^[\x21\x23-\x5b\x5d-\x7e]+$")
_PARAM_KEY_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,64}$")
_MAX_AUTH_PARAMS = 20


def _check_scopes(v: str | None) -> str | None:
    if v is None:
        return None
    for token in re.split(r"[\s,]+", v):
        if token and not _SCOPE_TOKEN_RE.match(token):
            raise ValueError(f"invalid scope {token!r}")
    return v.strip()


def _check_auth_params(v: dict[str, str] | None) -> dict[str, str] | None:
    if v is None:
        return None
    if len(v) > _MAX_AUTH_PARAMS:
        raise ValueError(f"at most {_MAX_AUTH_PARAMS} extra parameters")
    out: dict[str, str] = {}
    for key, value in v.items():
        key = key.strip()
        if not _PARAM_KEY_RE.match(key):
            raise ValueError(f"invalid parameter name {key!r}")
        if key in RESERVED_AUTH_PARAMS:
            raise ValueError(f"'{key}' is set by the sign-in itself and can't be overridden")
        if any(ord(c) < 0x20 for c in value) or len(value) > 512:
            raise ValueError(f"invalid value for parameter '{key}'")
        out[key] = value
    return out


def _check_authorization_server(v: str | None) -> str | None:
    if v is None or not v.strip():
        return None if v is None else ""
    url = urlsplit(v.strip())
    loopback = url.hostname in ("localhost", "127.0.0.1", "::1")
    if not url.hostname or not (url.scheme == "https" or (url.scheme == "http" and loopback)):
        raise ValueError("the authorization server must be an https:// URL")
    return v.strip()


class _OAuthFields(BaseModel):
    """The ``oauth`` sign-in settings, optional in a create and in an update."""

    oauth_client_id: str | None = Field(default=None, max_length=255)
    # Write-only: omitted keeps the stored secret, "" clears it.
    oauth_client_secret: str | None = Field(default=None, max_length=1024)
    # Space- or comma-separated; empty requests what the server advertises.
    oauth_scopes: str | None = Field(default=None, max_length=2048)
    # Added to the authorization URL (e.g. ``access_type=offline``).
    oauth_auth_params: dict[str, str] | None = None
    # Pins sign-in and renewal to this authorization server (empty: discovered).
    oauth_authorization_server: str | None = Field(default=None, max_length=2048)
    # Whose sign-in it uses: "auto" (shared with the servers that have the same
    # client and authorization server), "own", or another server's id.
    oauth_credential: (
        Literal["auto", "own"] | Annotated[StrictInt, Field(ge=1, le=2**31 - 1)] | None
    ) = None

    @field_validator("oauth_scopes")
    @classmethod
    def _validate_scopes(cls, v: str | None) -> str | None:
        return _check_scopes(v)

    @field_validator("oauth_auth_params")
    @classmethod
    def _validate_auth_params(cls, v: dict[str, str] | None) -> dict[str, str] | None:
        return _check_auth_params(v)

    @field_validator("oauth_authorization_server")
    @classmethod
    def _validate_authorization_server(cls, v: str | None) -> str | None:
        return _check_authorization_server(v)


class UserServerBase(_OAuthFields):
    name: str = Field(min_length=1, max_length=64)
    transport: str = Field(pattern=r"^(streamable_http|stdio)$")
    url: str | None = None
    command: str | None = None
    args: list[str] = Field(default_factory=list)
    headers: dict[str, str] = Field(default_factory=dict)
    auth: MCPServerAuth = "none"
    auth_tenant: str | None = None
    auth_resource: str | None = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str) -> str:
        return _normalize_name(v)


class UserServerCreate(UserServerBase):
    pass


class UserServerUpdate(_OAuthFields):
    name: str | None = Field(default=None, min_length=1, max_length=64)
    transport: str | None = Field(default=None, pattern=r"^(streamable_http|stdio)$")
    url: str | None = None
    command: str | None = None
    args: list[str] | None = None
    headers: dict[str, str] | None = None
    auth: MCPServerAuth | None = None
    auth_tenant: str | None = None
    auth_resource: str | None = None

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str | None) -> str | None:
        return None if v is None else _normalize_name(v)


class MCPAuthDetectRequest(BaseModel):
    url: str = Field(min_length=1)


class MCPAuthDetection(BaseModel):
    """What an MCP server's endpoint says about the sign-in it expects."""

    # False when the server answered without asking for credentials.
    auth_required: bool
    # The mode Precursor can use for it: ``azure_cli`` when the server
    # advertises an Entra authorization server, else ``none``.
    auth: MCPServerAuth
    # Entra tenant the server's authorization server lives in (empty for the
    # multi-tenant ``organizations``/``common`` authorities).
    tenant: str | None = None
    # Application ID URI to request the token for, derived from the advertised scope.
    resource: str | None = None
    # One line for the editor: what was found, or why detection failed.
    message: str


class MCPOAuthRedirect(BaseModel):
    """The redirect URI to register with an OAuth provider for a user server."""

    redirect_uri: str

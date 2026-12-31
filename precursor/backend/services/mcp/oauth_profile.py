"""What distinguishes one server's browser OAuth sign-in from another's.

The sign-in machinery in :mod:`workiq_preview` (token storage, loopback
callback, silent and interactive re-auth) is the same for every server that
signs in through Precursor's browser flow: the hosted WorkIQ preview, the
Agent 365 servers and the user-added servers with ``auth = "oauth"``. An
:class:`OAuthProfile` holds everything that differs between them.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import mcp.client.auth.oauth2 as _sdk_oauth2
from mcp.client.auth.utils import issuers_match
from mcp.shared.auth import OAuthClientInformationFull, OAuthMetadata

logger = logging.getLogger(__name__)

# Path of the loopback redirect URI unless a profile says otherwise.
DEFAULT_REDIRECT_PATH = "/callback"

# Parameters of the authorization request that the flow itself owns: a
# profile's extra parameters may not replace them (``scope`` has its own field).
RESERVED_AUTH_PARAMS = frozenset(
    {
        "client_id",
        "redirect_uri",
        "response_type",
        "state",
        "code_challenge",
        "code_challenge_method",
        "scope",
        "resource",
    }
)


@dataclass(frozen=True, slots=True)
class OAuthProfile:
    """Everything that distinguishes one OAuth-protected MCP endpoint.

    Profiles that authenticate as the same client against the same resource
    deliberately **share** ``tokens_key``: one token is valid for all of them, so
    sharing spares the user a redundant sign-in per server (see
    :mod:`~precursor.backend.services.mcp.agent365`). :attr:`auth_family` names
    that group, and single-flight sign-in is serialized on it.
    """

    # MCP server name — the identity used on the event bus and in log lines.
    server: str
    # Human-facing name shown in the sign-in page and error messages.
    label: str
    # The MCP endpoint whose 401 drives the OAuth discovery.
    url: str
    # Empty: the authorization server registers a client for Precursor (RFC
    # 7591), stored under :attr:`client_key`.
    client_id: str
    redirect_port: int
    client_name: str
    tokens_key: str
    issued_at_key: str
    login_hint_key: str
    # Loopback host and path of the redirect URI. Entra ignores the *port* of a
    # public client's loopback redirect, but the host and path must match the
    # registration character for character — and the two WorkIQ client apps were
    # registered differently (the preview client with ``localhost``/``/callback``,
    # the Agent 365 one with ``localhost``/``/``). ``localhost`` and ``127.0.0.1``
    # are *not* interchangeable to Entra. The callback listener binds 127.0.0.1
    # and ignores the path either way.
    redirect_host: str = "localhost"
    redirect_path: str = DEFAULT_REDIRECT_PATH
    # Re-send the granted scope on refresh (see _WorkIQOAuthClientProvider).
    refresh_with_granted_scope: bool = False
    # A confidential client's secret, sent to the token endpoint. Kept out of
    # ``repr`` so a profile in a log line never carries it.
    client_secret: str | None = field(default=None, repr=False)
    # Scopes to request, replacing what the server advertises (None: advertised).
    scopes: str | None = None
    # Extra parameters added to the authorization URL (e.g. Google's
    # ``access_type=offline``); they win over every other value but the
    # :data:`RESERVED_AUTH_PARAMS`.
    auth_params: tuple[tuple[str, str], ...] = ()
    # The authorization server this credential is pinned to: discovery, sign-in
    # and renewal use it whatever the MCP server advertises.
    authorization_server: str | None = None
    # Where the issuer of the current tokens is recorded at sign-in, so a refresh
    # only ever goes back to it (user servers; ``None`` for the built-ins).
    issuer_key: str | None = None
    # Where the client an authorization server registered is stored (user
    # servers with no client ID entered).
    client_key: str | None = None
    # Entra's conventions: ask for ``offline_access`` (Entra's refresh token) and
    # drop the ``prompt=consent`` the SDK adds for it. Other providers get the
    # authorization URL as the SDK and the profile build it.
    entra: bool = True
    # Fall back to an ephemeral loopback port when the registered one is busy
    # (only for clients whose provider ignores the redirect port).
    port_fallback: bool = True
    # Whether the hands-free re-auth (the invisible ``prompt=none`` pass and the
    # self-opened browser) may run for this credential.
    hands_free: bool = True

    @property
    def redirect_uri(self) -> str:
        return f"http://{self.redirect_host}:{self.redirect_port}{self.redirect_path}"

    @property
    def auth_family(self) -> str:
        """Identity of the credential this profile shares with its siblings.

        Profiles storing tokens under the same key are one sign-in: they must not
        run competing browser flows, so locks and cancellations key on this
        rather than on :attr:`server`.
        """
        return self.tokens_key

    @property
    def registers_client(self) -> bool:
        """Whether the client comes from dynamic registration, not the settings."""
        return not self.client_id

    @property
    def token_auth_method(self) -> str:
        """How the token endpoint authenticates this client (RFC 7591 names)."""
        return "client_secret_post" if self.client_secret else "none"


def with_supported_auth_method(
    client: OAuthClientInformationFull | None, metadata: OAuthMetadata | None
) -> OAuthClientInformationFull | None:
    """``client`` authenticating the way its authorization server accepts.

    A client with a secret sends it in the request body by default; a server
    that lists only HTTP Basic among its methods gets it that way instead.
    """
    if client is None or not client.client_secret or metadata is None:
        return client
    # RFC 8414 §2: an omitted list means ``client_secret_basic``.
    supported = metadata.token_endpoint_auth_methods_supported
    if supported is None:
        supported = ["client_secret_basic"]
    if "client_secret_post" in supported or "client_secret_basic" not in supported:
        return client
    return client.model_copy(update={"token_endpoint_auth_method": "client_secret_basic"})


def _accept_root_issuer_spellings() -> None:
    """Let MCP's metadata issuer check take a root issuer with or without its slash.

    A protected resource lists its authorization servers as URLs, so a bare
    origin comes back with a trailing slash (Google's lists
    ``https://accounts.google.com/``) while the server's own metadata names it
    without one. The SDK counts the two as the same server only on its legacy
    path (``issuers_match``); with resource metadata it compares strictly and
    aborts every such sign-in with "issuer mismatch". Anything else is still
    compared exactly. Rebinds the name ``mcp.client.auth.oauth2`` calls.
    """
    sdk = _sdk_oauth2
    strict = getattr(sdk, "validate_metadata_issuer", None)
    if strict is None or getattr(strict, "_precursor_root_slash", False):
        if strict is None:
            logger.warning("MCP's OAuth client no longer exposes validate_metadata_issuer.")
        return

    def validate_metadata_issuer(oauth_metadata: OAuthMetadata, expected_issuer: str) -> None:
        if issuers_match(str(oauth_metadata.issuer), expected_issuer):
            return
        strict(oauth_metadata, expected_issuer)

    validate_metadata_issuer._precursor_root_slash = True  # type: ignore[attr-defined]
    sdk.validate_metadata_issuer = validate_metadata_issuer  # type: ignore[attr-defined]


_accept_root_issuer_spellings()

"""User-defined MCP server entry."""

from __future__ import annotations

from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, mapped_column

from precursor.backend.models.base import Base, TimestampMixin


class MCPServer(Base, TimestampMixin):
    __tablename__ = "mcp_servers"

    id: Mapped[int] = mapped_column(primary_key=True)
    # Logical name used as the catalog key and slash-namespacing prefix.
    # Must be unique across built-ins and user-defined entries.
    name: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    # "streamable_http" or "stdio".
    transport: Mapped[str] = mapped_column(String(20), nullable=False)
    # streamable_http only.
    url: Mapped[str | None] = mapped_column(Text, nullable=True)
    # stdio only.
    command: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # JSON-encoded list[str] for stdio args.
    args_json: Mapped[str] = mapped_column(Text, nullable=False, default="[]")
    # JSON-encoded dict[str, str] of HTTP headers (e.g. Authorization).
    headers_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    # How Precursor authenticates to a streamable_http server: "none" (static
    # headers only), "azure_cli" (an Entra token from the user's `az login`) or
    # "oauth" (Precursor's browser sign-in, services/mcp/user_oauth.py).
    auth: Mapped[str] = mapped_column(
        String(20), nullable=False, default="none", server_default="none"
    )
    # azure_cli only: the Entra tenant to request the token in (empty = the
    # CLI's default tenant) and the resource (application ID URI) it is for.
    auth_tenant: Mapped[str | None] = mapped_column(String(255), nullable=True)
    auth_resource: Mapped[str | None] = mapped_column(Text, nullable=True)
    # oauth only: the client registered with the provider (its secret is never
    # returned by the API), the scopes to request (space-separated; empty = what
    # the server advertises), extra authorization-URL parameters as a JSON
    # dict[str, str], and the authorization server sign-in is pinned to (empty:
    # the one the MCP server advertises).
    oauth_client_id: Mapped[str | None] = mapped_column(String(255), nullable=True)
    oauth_client_secret: Mapped[str | None] = mapped_column(Text, nullable=True)
    oauth_scopes: Mapped[str | None] = mapped_column(Text, nullable=True)
    oauth_auth_params_json: Mapped[str] = mapped_column(
        Text, nullable=False, default="{}", server_default="{}"
    )
    oauth_authorization_server: Mapped[str | None] = mapped_column(Text, nullable=True)
    # oauth only: whose sign-in it uses. Empty: automatic (one sign-in for the
    # servers with the same client and authorization server); "own": its own;
    # a server's id: that server's (services/mcp/oauth_groups.py).
    oauth_credential: Mapped[str | None] = mapped_column(String(32), nullable=True)

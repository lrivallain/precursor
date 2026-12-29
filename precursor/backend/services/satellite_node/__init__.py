"""The satellite's own process (ADR-0003): no database, no web server.

``config`` holds its pairing with the gateway, ``policy`` what it shares,
``tools`` the MCP server it serves within that policy, and ``link`` the
outbound connection that carries it.
"""

"""Satellites: other machines lending their tools to this gateway (ADR-0003).

A satellite keeps one outbound WebSocket to the gateway, through the gateway's
private dev tunnel. MCP sessions travel over it (``mux``), framed by ``frames``.
The gateway side is ``hub`` (who is online, MCP sessions to a satellite),
``gateway_link`` (one connection) and ``entries`` (the MCP server entries);
the satellite's own process lives in ``services/satellite_node``.
"""

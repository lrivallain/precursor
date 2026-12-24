"""The colours an instance can be shown in. Stdlib only, like ``instances``."""

from __future__ import annotations

import re

_COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")

# Names accepted for --color: the collections' accents, and a few more (no
# amber: the logo's dot is amber).
NAMED_COLORS = {
    "sky": "#0ea5e9",
    "cyan": "#06b6d4",
    "teal": "#14b8a6",
    "emerald": "#10b981",
    "green": "#22c55e",
    "orange": "#f97316",
    "red": "#ef4444",
    "rose": "#f43f5e",
    "pink": "#ec4899",
    "violet": "#8b5cf6",
    "indigo": "#6366f1",
    "slate": "#64748b",
}


def valid_color(color: str) -> str:
    """``color`` when it is a ``#rgb`` / ``#rrggbb`` hex colour, else empty."""
    return color if _COLOR_RE.match(color) else ""


def hex_of(value: str) -> str:
    """A hex colour from ``#rgb`` / ``#rrggbb`` or a name in :data:`NAMED_COLORS`; "" if neither."""
    value = value.strip()
    return NAMED_COLORS.get(value.lower()) or valid_color(value).lower()

"""Plugin schemas: how a plugin can be installed into this instance."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class PluginEnvironment(BaseModel):
    """``GET /api/plugins/environment``."""

    #: Which installer owns the environment Precursor runs in.
    installer: Literal["uv-tool", "uv-venv", "pip"]
    #: The command a user can run themselves, with ``<package>`` to substitute.
    command_template: str
    #: For an installed plugin, keyed by its canonical name: the command for
    #: another release of it. ``command_template`` restates every plugin, so on
    #: a ``uv tool`` install it would name that one twice.
    reinstall_templates: dict[str, str] = Field(default_factory=dict)
    python: str
    #: Whether the server may run the install itself right now.
    can_install: bool
    #: Whether it could, if the user opted in: drives the opt-in checkbox.
    installable_here: bool
    reason: str | None = None
    #: False where the process can't restart itself; the UI asks for a manual one.
    restart_supported: bool

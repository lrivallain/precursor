"""The command shown for installing another release of an installed plugin (#712).

On a ``uv tool`` install the generic command restates every installed plugin, so
filling it with a new release of one of them named that plugin twice, which uv
refuses.
"""

from __future__ import annotations

import shlex
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from precursor.backend.main import create_app
from tests.test_plugins import LOCAL, _receipt, _uv_tool_env

_JARVIS_OLD = "https://example.invalid/v2026.12.3/precursor_jarvis-2026.12.3-py3-none-any.whl"
_JARVIS_NEW = "https://example.invalid/v2026.12.4/precursor_jarvis-2026.12.4-py3-none-any.whl"


def test_the_command_for_another_release_of_a_plugin_names_it_once(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Its own template leaves the installed release out, as the in-app upgrade does."""
    from precursor.backend.plugins import install as install_mod

    _uv_tool_env(
        monkeypatch,
        tmp_path,
        _receipt(
            '{ name = "precursor-ai", extras = ["tray"] }',
            '{ name = "precursor-kanban" }',
            f'{{ name = "precursor_jarvis", url = "{_JARVIS_OLD}" }}',
        ),
    )
    env = install_mod.detect_environment()
    assert set(env.reinstall_templates) == {"precursor-kanban", "precursor-jarvis"}

    requirement = f"precursor-jarvis @ {_JARVIS_NEW}"
    rendered = env.reinstall_templates["precursor-jarvis"].format(package=shlex.quote(requirement))
    assert _JARVIS_OLD not in rendered
    assert "--with precursor-kanban" in rendered
    # What the server runs to install that release, bar the upgrade flag.
    assert rendered == shlex.join(install_mod.install_command(requirement, env, upgrade=False))


def test_the_environment_route_sends_the_reinstall_templates(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _uv_tool_env(
        monkeypatch,
        tmp_path,
        _receipt(
            '{ name = "precursor-ai" }', f'{{ name = "precursor-jarvis", url = "{_JARVIS_OLD}" }}'
        ),
    )
    with TestClient(create_app()) as client:
        env = client.get("/api/plugins/environment", headers=LOCAL).json()

    template = env["reinstall_templates"]["precursor-jarvis"]
    assert "<package>" in template and _JARVIS_OLD not in template
    assert _JARVIS_OLD in env["command_template"]

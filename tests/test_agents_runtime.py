"""Copilot CLI resolution — the capability probe behind Agents mode.

The probe is the seam that decides whether Settings offers Agents mode at all,
and it broke silently once already: ``github-copilot-sdk`` 1.0.11 swapped its
platform-specific bundled-binary wheels for a pure-Python wheel that downloads
the CLI on first use, which moved the private symbol the probe reached for. The
whole lookup sat inside ``except Exception``, so a perfectly good install just
reported "runtime binary not found".

These tests pin the layering that replaced it — and, just as importantly, that
the probe stays *read-only*: it must never trigger the SDK's download.

The SDK is a normal dependency now, but these tests still fake it: each one
states which of the four sources exists and asserts which one wins, which the
real package (whose cache state depends on the machine) cannot express.
"""

from __future__ import annotations

import importlib.machinery
import os
import stat
import sys
import types
from pathlib import Path

import pytest

from precursor.backend.services.agents import runtime

# Captured at import, before any fixture runs: ``conftest`` installs an autouse
# fixture that replaces ``agents_available`` with a stub, so app startup never
# spawns a real CLI. These tests are the ones that *do* want the real probe, and
# the fixture keeps no public handle on what it displaced.
_REAL_AGENTS_AVAILABLE = runtime.agents_available

_MISSING = object()


@pytest.fixture(autouse=True)
def _neutral_environment(monkeypatch, tmp_path):
    """Hide the developer's own Copilot CLI so tests see only what they install.

    Without this, a machine with a system-wide ``copilot`` (Homebrew, npm) would
    resolve at the ``PATH`` step and quietly pass the tests that assert a *miss*.
    """
    monkeypatch.setattr(runtime, "agents_available", _REAL_AGENTS_AVAILABLE)
    monkeypatch.delenv("COPILOT_CLI_PATH", raising=False)
    empty = tmp_path / "empty-path"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))


def _fake_sdk(monkeypatch, *, cached: str | object | None = _MISSING) -> None:
    """Install a fake ``copilot`` package so ``sdk_installed()`` reports True.

    ``cached`` mirrors what the SDK's download cache would answer; ``_MISSING``
    omits ``copilot._cli_download`` entirely, reproducing an SDK line that
    predates it.
    """
    pkg = types.ModuleType("copilot")
    pkg.__spec__ = importlib.machinery.ModuleSpec("copilot", loader=None, is_package=True)
    pkg.__path__ = []  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "copilot", pkg)
    # The probe must resolve without ever reaching the downloader, so leave a
    # landmine on the symbol that would fetch ~100 MB.
    monkeypatch.setitem(sys.modules, "copilot.client", types.ModuleType("copilot.client"))
    if cached is _MISSING:
        monkeypatch.setitem(sys.modules, "copilot._cli_download", None)
        return
    download = types.ModuleType("copilot._cli_download")
    download.get_cached_cli_path = lambda version=None: cached  # type: ignore[attr-defined]
    download.get_or_download_cli = _never_download  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "copilot._cli_download", download)


def _never_download(*_args, **_kwargs):  # pragma: no cover - guard, must not run
    raise AssertionError("the capability probe must not download the Copilot CLI")


def _executable(path: Path) -> str:
    """Create a runnable stub at ``path`` and return it as a string."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    return str(path)


def test_explicit_env_path_wins(monkeypatch, tmp_path) -> None:
    pinned = _executable(tmp_path / "pinned" / "copilot")
    _fake_sdk(monkeypatch, cached=_executable(tmp_path / "cache" / "copilot"))
    monkeypatch.setenv("COPILOT_CLI_PATH", pinned)

    assert runtime.runtime_binary_path() == pinned


def test_stale_env_path_falls_through(monkeypatch, tmp_path) -> None:
    """A ``COPILOT_CLI_PATH`` left over from an uninstall must not win."""
    cached = _executable(tmp_path / "cache" / "copilot")
    _fake_sdk(monkeypatch, cached=cached)
    monkeypatch.setenv("COPILOT_CLI_PATH", str(tmp_path / "gone" / "copilot"))

    assert runtime.runtime_binary_path() == cached


def test_no_sdk_means_no_binary(monkeypatch, tmp_path) -> None:
    """A missing SDK is a broken install now, and the wording must say so.

    It stopped being "an extra you forgot": the package is a declared
    dependency, so pointing at an install command the user cannot usefully run
    would send them the wrong way.
    """
    _executable(tmp_path / "bin" / "copilot")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setattr(runtime, "sdk_installed", lambda: False)

    assert runtime.runtime_binary_path() is None
    ok, detail = runtime.agents_available()
    assert ok is False
    assert "microsoft-copilot-sdk" in detail
    assert "reinstall" in detail.lower()
    assert "--extra agents" not in detail


def test_sdk_cache_beats_path(monkeypatch, tmp_path) -> None:
    cached = _executable(tmp_path / "cache" / "copilot")
    _executable(tmp_path / "bin" / "copilot")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    _fake_sdk(monkeypatch, cached=cached)

    assert runtime.runtime_binary_path() == cached


@pytest.mark.skipif(sys.platform == "win32", reason="PATH lookup needs a suffixed exe on Windows")
def test_system_cli_on_path_is_used_when_cache_is_empty(monkeypatch, tmp_path) -> None:
    """The regression: a system-wide CLI install is a usable runtime.

    The SDK's cache is keyed by the exact CLI version it pins, so a machine
    holding only *other* versions reads as a miss — which is how a box with
    ``/opt/homebrew/bin/copilot`` still reported the runtime as unavailable.
    """
    on_path = _executable(tmp_path / "bin" / "copilot")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    _fake_sdk(monkeypatch, cached=None)

    assert runtime.runtime_binary_path() == on_path
    ok, detail = runtime.agents_available()
    assert ok is True
    assert on_path in detail


@pytest.mark.skipif(sys.platform == "win32", reason="PATH lookup needs a suffixed exe on Windows")
def test_missing_download_module_still_resolves(monkeypatch, tmp_path) -> None:
    """An SDK without ``_cli_download`` must degrade, not fail the whole probe."""
    on_path = _executable(tmp_path / "bin" / "copilot")
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    _fake_sdk(monkeypatch)

    assert runtime.runtime_binary_path() == on_path


def _on_path_cli(folder: Path) -> str:
    """A ``copilot`` that ``shutil.which`` finds in ``folder`` on this platform."""
    return _executable(folder / ("copilot.exe" if sys.platform == "win32" else "copilot"))


def _same_file(found: str | None, expected: str) -> bool:
    return found is not None and os.path.normcase(found) == os.path.normcase(expected)


def test_vscode_launcher_on_path_is_not_the_cli(monkeypatch, tmp_path) -> None:
    """VS Code's ``copilot-shim`` launcher exits 127 without the CLI (#690).

    Taking it for the CLI made every start fail, and Settings never offered the
    install; skipping it reads as "not installed yet", which offers it.
    """
    _on_path_cli(tmp_path / "Microsoft VS Code" / "bin" / "copilot-shim")
    monkeypatch.setenv("PATH", str(tmp_path / "Microsoft VS Code" / "bin" / "copilot-shim"))
    _fake_sdk(monkeypatch, cached=None)

    assert runtime.runtime_binary_path() is None
    ok, detail = runtime.agents_available()
    assert ok is False
    assert "not installed yet" in detail


def test_a_cli_listed_after_the_vscode_launcher_still_resolves(monkeypatch, tmp_path) -> None:
    _on_path_cli(tmp_path / "copilot-shim")
    real = _on_path_cli(tmp_path / "npm")
    entries = ["", str(tmp_path / "copilot-shim") + os.sep, str(tmp_path / "npm")]
    monkeypatch.setenv("PATH", os.pathsep.join(entries))
    _fake_sdk(monkeypatch, cached=None)

    assert _same_file(runtime.runtime_binary_path(), real)


def test_an_empty_path_entry_still_means_the_current_directory(monkeypatch, tmp_path) -> None:
    here = _on_path_cli(tmp_path / "here")
    (tmp_path / "empty").mkdir()
    monkeypatch.chdir(tmp_path / "here")
    monkeypatch.setenv("PATH", os.pathsep + str(tmp_path / "empty"))
    _fake_sdk(monkeypatch, cached=None)

    assert _same_file(runtime.runtime_binary_path(), here)


def test_a_launcher_in_the_current_directory_does_not_hide_the_cli(monkeypatch, tmp_path) -> None:
    """Windows' bare-name lookup tries the current directory before each entry."""
    _on_path_cli(tmp_path / "copilot-shim")
    real = _on_path_cli(tmp_path / "npm")
    monkeypatch.chdir(tmp_path / "copilot-shim")
    monkeypatch.setenv("PATH", str(tmp_path / "npm"))
    _fake_sdk(monkeypatch, cached=None)

    assert _same_file(runtime.runtime_binary_path(), real)


@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need privileges on Windows")
def test_a_link_to_the_vscode_launcher_is_not_the_cli(monkeypatch, tmp_path) -> None:
    launcher = _executable(tmp_path / "copilot-shim" / "copilot")
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "copilot").symlink_to(launcher)
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    _fake_sdk(monkeypatch, cached=None)

    assert runtime.runtime_binary_path() is None


def test_nothing_resolves_reports_actionable_detail(monkeypatch) -> None:
    _fake_sdk(monkeypatch, cached=None)

    assert runtime.runtime_binary_path() is None
    ok, detail = runtime.agents_available()
    assert ok is False
    assert "COPILOT_CLI_PATH" in detail


def test_runtime_env_pins_the_resolved_binary(monkeypatch, tmp_path) -> None:
    """The manager hands the probe's answer to the SDK over its env contract.

    Otherwise the SDK re-resolves on its own — and its last step *downloads*, so
    a PATH-only machine would pass the probe and then pull the CLI at startup.
    """
    resolved = _executable(tmp_path / "bin" / "copilot")
    monkeypatch.setattr(runtime, "runtime_binary_path", lambda: resolved)

    env = runtime.runtime_env()
    assert env["COPILOT_CLI_PATH"] == resolved
    assert env["PATH"] == os.environ["PATH"]


def test_runtime_env_omits_the_pin_when_unresolved(monkeypatch) -> None:
    monkeypatch.setattr(runtime, "runtime_binary_path", lambda: None)

    assert "COPILOT_CLI_PATH" not in runtime.runtime_env()


# --- The 2.0 client (issue #509) -------------------------------------------


@pytest.mark.parametrize(
    ("level", "expected"),
    [
        ("INFO", "info"),
        ("warn", "warning"),
        ("CRITICAL", "error"),
        ("debug", "debug"),
        ("x", "info"),
    ],
)
def test_sdk_log_level_maps_onto_the_runtime_levels(level, expected) -> None:
    assert runtime.sdk_log_level(level) == expected


def test_build_client_spawns_the_probed_binary(monkeypatch, tmp_path) -> None:
    """The client drives the exact binary Settings reported, over stdio."""
    resolved = _executable(tmp_path / "bin" / "copilot")
    monkeypatch.setattr(runtime, "runtime_binary_path", lambda: resolved)
    monkeypatch.setattr(runtime, "agents_home_dir", lambda: str(tmp_path / "home"))
    calls: dict[str, dict] = {}

    def _spawned(**kwargs):
        calls["runtime"] = kwargs
        return "connection"

    def _client(**kwargs):
        calls["client"] = kwargs
        return "client"

    sdk = types.SimpleNamespace(
        CopilotClient=_client,
        RuntimeConnection=types.SimpleNamespace(for_spawned_stdio=_spawned),
    )

    assert runtime.build_client(sdk) == "client"
    assert calls["client"]["mode"] == "coding-agent"
    assert calls["client"]["runtime"] == "connection"
    assert calls["client"]["observability"]["log_level"] in {"info", "debug", "warning", "error"}
    assert calls["runtime"]["path"] == resolved
    assert calls["runtime"]["env"]["COPILOT_CLI_PATH"] == resolved
    assert calls["runtime"]["base_directory"] == str(tmp_path / "home")


@pytest.fixture
def _fresh_rpc_cache():
    runtime.load_rpc.cache_clear()
    runtime._import_sdk.cache_clear()
    yield
    runtime.load_rpc.cache_clear()
    runtime._import_sdk.cache_clear()


@pytest.mark.usefixtures("_fresh_rpc_cache")
def test_load_rpc_returns_the_public_module(monkeypatch) -> None:
    """``copilot.generated`` is private in 2.0; ``copilot.rpc`` is its public home."""
    _fake_sdk(monkeypatch)
    public = types.ModuleType("copilot.rpc")
    monkeypatch.setitem(sys.modules, "copilot.rpc", public)

    assert runtime.load_rpc() is public

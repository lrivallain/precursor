"""Update discovery — channel selection and "is this newer than me" logic.

The two channels answer that question differently on purpose: tagged releases
are ordered so they compare by version, while dev builds are not (two branches
can share a base version), so they compare by commit.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest

from precursor.backend import config
from precursor.backend.services import updates

_applies_out_of_process = updates.applies_out_of_process


@pytest.fixture(autouse=True)
def _clean(monkeypatch: pytest.MonkeyPatch):
    updates.invalidate()
    # The tests below are about matching the running build ("" channel), not
    # about the shipped default.
    monkeypatch.setenv("PRECURSOR_UPDATE_CHANNEL", "")
    config.get_settings.cache_clear()
    # On Windows a uv-tool update hands off to a detached helper that runs the
    # real `uv tool install`. The tests below exercise the in-process install;
    # the hand-off has its own tests at the end of this file.
    monkeypatch.setattr(updates, "applies_out_of_process", lambda _info: False)
    yield
    updates.invalidate()
    config.get_settings.cache_clear()


def test_dev_version_defaults_to_nightly(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updates, "__version__", "2026.7.1.dev227+gec9a0145f.d20260826")
    assert updates.default_channel() == "nightly"


def test_tagged_version_defaults_to_stable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updates, "__version__", "2026.7.0")
    assert updates.default_channel() == "stable"


def test_configured_channel_wins(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PRECURSOR_UPDATE_CHANNEL", "stable")
    config.get_settings.cache_clear()
    monkeypatch.setattr(updates, "__version__", "2026.7.1.dev1+gabc.d20260826")
    assert updates.default_channel() == "stable"


def test_version_ordering_is_calver_numeric() -> None:
    key = updates._version_key
    assert key("2026.7.0") < key("2026.7.1")
    assert key("2026.7.0") < key("2026.10.0")  # not lexicographic
    assert key("2026.7.0") < key("2027.1.0")
    # A dev build compares by its base version, ignoring the local part.
    assert key("2026.7.1.dev5+gabc.d20260826") == key("2026.7.1")


def _client_returning(payload: Any, *, url_check: str | None = None):
    def handler(request: httpx.Request) -> httpx.Response:
        if url_check:
            assert url_check in str(request.url)
        return httpx.Response(200, json=payload)

    return httpx.MockTransport(handler)


def _patch_client(monkeypatch: pytest.MonkeyPatch, transport: httpx.MockTransport) -> None:
    original = httpx.Client

    def factory(*args: Any, **kwargs: Any) -> httpx.Client:
        kwargs["transport"] = transport
        return original(*args, **kwargs)

    monkeypatch.setattr(updates.httpx, "Client", factory)


def test_nightly_reports_an_update_on_a_different_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updates, "__version__", "2026.7.1.dev227+gaaaaaaaaa.d20260826")
    _patch_client(
        monkeypatch,
        _client_returning(
            {
                "version": "2026.7.1.dev230",
                "commit": "bbbbbbbbb",
                "wheel_url": "https://example.invalid/precursor_ai-2026.7.1.dev230-py3-none-any.whl",
                "extra_wheel_urls": [
                    "https://example.invalid/precursor_kanban-0.1-py3-none-any.whl"
                ],
            },
            url_check="releases/download/nightly/version.json",
        ),
    )
    info = updates.check(force=True)
    assert info.channel == "nightly"
    assert info.update_available is True
    assert info.latest_commit == "bbbbbbbbb"
    assert info.extra_wheel_urls == (
        "https://example.invalid/precursor_kanban-0.1-py3-none-any.whl",
    )


def test_nightly_reports_no_update_on_the_same_commit(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updates, "__version__", "2026.7.1.dev227+gaaaaaaaaa.d20260826")
    _patch_client(
        monkeypatch,
        _client_returning({"version": "2026.7.1.dev227", "commit": "aaaaaaaaa", "wheel_url": "x"}),
    )
    assert updates.check(force=True).update_available is False


def test_stable_compares_versions(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(updates, "__version__", "2026.7.0")
    _patch_client(
        monkeypatch,
        _client_returning(
            {
                "tag_name": "v2026.8.0",
                "assets": [
                    {
                        "name": "precursor_ai-2026.8.0-py3-none-any.whl",
                        "browser_download_url": "https://example.invalid/w.whl",
                    }
                ],
            }
        ),
    )
    info = updates.check(force=True)
    assert info.channel == "stable"
    assert info.update_available is True
    assert info.latest_version == "2026.8.0"


def test_a_failed_check_is_reported_not_swallowed(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(404)

    _patch_client(monkeypatch, httpx.MockTransport(handler))
    info = updates.check(force=True)
    assert info.error is not None
    # "couldn't ask" must never be presented as "up to date".
    assert info.update_available is False


def test_results_are_cached(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    def handler(_request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(200, json={"version": "1", "commit": "c", "wheel_url": "w"})

    _patch_client(monkeypatch, httpx.MockTransport(handler))
    updates.check(force=True)
    updates.check()
    updates.check()
    assert calls["n"] == 1


def test_source_checkout_is_the_install_mode_here() -> None:
    assert updates.install_mode() == "source"


def test_a_relocated_tool_dir_is_still_a_tool_install(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`UV_TOOL_DIR` moves the environment off the `…/uv/tools/…` path; the
    receipt uv writes into it is what still says how to update it."""
    env = tmp_path / "custom-tools" / "precursor-ai"
    env.mkdir(parents=True)
    monkeypatch.setattr(updates, "is_source_checkout", lambda: False)
    monkeypatch.setattr(updates.sys, "prefix", str(env))
    assert updates.install_mode() == "wheel"
    (env / "uv-receipt.toml").write_text("[tool]\nrequirements = []\n", encoding="utf-8")
    assert updates.install_mode() == "uv-tool"


def test_only_the_rolling_nightly_release_is_a_nightly_asset() -> None:
    repo = config.get_settings().update_repo
    assert updates.is_nightly_asset(
        f"https://github.com/{repo}/releases/download/nightly/precursor_ai-1-py3-none-any.whl"
    )
    # A tagged release's files are immutable; so is anything off GitHub.
    assert not updates.is_nightly_asset(
        f"https://github.com/{repo}/releases/download/v2026.9.0/precursor_ai-1-py3-none-any.whl"
    )
    assert not updates.is_nightly_asset("https://example.invalid/nightly/x.whl")
    assert not updates.is_nightly_asset("")


def test_the_published_nightly_is_cached_unless_forced(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        assert "releases/download/nightly/version.json" in str(request.url)
        # Never credentials: the manifest is a public asset on another origin.
        assert "authorization" not in request.headers
        return httpx.Response(
            200,
            json={"version": "2026.9.1.dev77", "wheel_url": "w", "extra_wheel_urls": ["k"]},
        )

    monkeypatch.setenv("GITHUB_TOKEN", "t")
    _patch_client(monkeypatch, httpx.MockTransport(handler))
    build = updates.published_nightly()
    assert build == updates.NightlyBuild("2026.9.1.dev77", "w", ("k",))
    updates.published_nightly()
    assert calls["n"] == 1
    updates.published_nightly(force=True)
    assert calls["n"] == 2


def test_an_unreadable_nightly_manifest_is_unknown_not_an_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_client(monkeypatch, httpx.MockTransport(lambda _r: httpx.Response(404)))
    assert updates.published_nightly(force=True) is None


def _write_receipt(
    tmp_path: Path,
    extras: list[str],
    *,
    siblings: tuple[str, ...] = ("precursor-kanban",),
    url: str = "",
) -> None:
    host = f'{{ name = "precursor-ai", extras = {json.dumps(extras)}'
    host += f', url = "{url}" }}' if url else " }"
    entries = [host, *(f'{{ name = "{name}" }}' for name in siblings)]
    (tmp_path / "uv-receipt.toml").write_text(
        "[tool]\nrequirements = [\n" + "".join(f"    {e},\n" for e in entries) + "]\n",
        encoding="utf-8",
    )


def test_extras_are_read_from_the_install_receipt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """What is installed is the truth; a configured list is a copy that drifts."""
    _write_receipt(tmp_path, ["tray", "agents"])
    monkeypatch.setattr(updates.sys, "prefix", str(tmp_path))
    assert updates.installed_extras() == ("tray", "agents")


def test_an_update_does_not_silently_drop_installed_extras(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The bug this guards: installing `[tray,agents]` and then updating against
    a configured `kanban` uninstalled the menu-bar icon and Agents mode without
    saying anything."""
    _write_receipt(tmp_path, ["tray", "agents"])
    monkeypatch.setattr(updates.sys, "prefix", str(tmp_path))
    monkeypatch.setenv("PRECURSOR_UPDATE_EXTRAS", "kanban")
    config.get_settings.cache_clear()

    requirement = updates._requirement()
    for extra in ("tray", "agents", "kanban"):
        assert extra in requirement, requirement


def test_the_setting_can_still_add_an_extra_not_yet_installed(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _write_receipt(tmp_path, ["tray"])
    monkeypatch.setattr(updates.sys, "prefix", str(tmp_path))
    monkeypatch.setenv("PRECURSOR_UPDATE_EXTRAS", "agents")
    config.get_settings.cache_clear()
    assert updates._requirement() == "precursor-ai[tray,agents]"


def test_a_missing_receipt_falls_back_to_the_setting(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(updates.sys, "prefix", str(tmp_path / "nothing-here"))
    monkeypatch.setenv("PRECURSOR_UPDATE_EXTRAS", "kanban")
    config.get_settings.cache_clear()
    assert updates.installed_extras() == ()
    assert updates._requirement() == "precursor-ai[kanban]"


def test_a_corrupt_receipt_is_not_fatal(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / "uv-receipt.toml").write_text("this is not toml [[[", encoding="utf-8")
    monkeypatch.setattr(updates.sys, "prefix", str(tmp_path))
    assert updates.installed_extras() == ()


def test_the_setting_can_drop_an_extra_the_receipt_records(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The escape hatch: an index that will never carry a plugin must be
    survivable without reinstalling the tool by hand."""
    _write_receipt(tmp_path, ["tray", "kanban"])
    monkeypatch.setattr(updates.sys, "prefix", str(tmp_path))
    monkeypatch.setenv("PRECURSOR_UPDATE_EXTRAS", "-kanban")
    config.get_settings.cache_clear()
    assert updates._requirement() == "precursor-ai[tray]"


def _default_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Settings as shipped: no variable and no `.env` (a developer's own one
    must not decide what these tests see)."""
    monkeypatch.delenv("PRECURSOR_UPDATE_EXTRAS", raising=False)
    monkeypatch.setattr(updates, "get_settings", lambda: config.Settings(_env_file=None))


def test_an_update_asks_for_no_extra_by_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Kanban is opt-in (#706): an install without it must not get it back on
    update, or an index that doesn't carry `precursor-kanban` fails every
    update's first attempt."""
    _default_settings(monkeypatch)
    _write_receipt(tmp_path, ["tray"])
    monkeypatch.setattr(updates.sys, "prefix", str(tmp_path))
    assert updates._requirement() == "precursor-ai[tray]"


def test_an_install_with_kanban_keeps_it_by_default(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Opting in is recorded by uv's receipt, which the update follows."""
    _default_settings(monkeypatch)
    _write_receipt(tmp_path, ["kanban", "tray"])
    monkeypatch.setattr(updates.sys, "prefix", str(tmp_path))
    assert updates._requirement() == "precursor-ai[kanban,tray]"


def test_no_receipt_and_no_setting_installs_the_lean_core(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _default_settings(monkeypatch)
    monkeypatch.setattr(updates.sys, "prefix", str(tmp_path / "nothing-here"))
    assert updates._requirement() == "precursor-ai"


def test_an_extra_pulling_only_a_precursor_plugin_is_optional() -> None:
    """`kanban` pulls `precursor-kanban` (a separate distribution); `tray` pulls
    third-party libraries the host itself uses."""
    assert updates.plugin_extras(["kanban", "tray", "postgres"]) == ("kanban",)


def _uv_resolution_failure() -> updates.UpdateError:
    return updates.UpdateError(
        "No solution found when resolving dependencies: Because precursor-kanban "
        "was not found in the package registry […]"
    )


def _record_installs(monkeypatch: pytest.MonkeyPatch, *, fails: str | None) -> list[list[str]]:
    """Capture the install commands, failing the ones that ask for ``fails``."""
    calls: list[list[str]] = []

    def fake_run(cmd: list[str], *, cwd: Path | None = None) -> str:
        calls.append(cmd)
        if fails is not None and any(fails in arg for arg in cmd):
            raise _uv_resolution_failure()
        return ""

    monkeypatch.setattr(updates, "_run", fake_run)
    monkeypatch.setattr(updates.shutil, "which", lambda _name: "/usr/bin/uv")
    monkeypatch.setattr(
        updates,
        "_extra_requirements",
        lambda: {"kanban": ("precursor-kanban",), "tray": ("pystray", "pillow")},
    )
    return calls


def _uv_tool_info() -> updates.UpdateInfo:
    return updates.UpdateInfo(
        current_version="2026.7.1",
        current_commit=None,
        latest_version="2026.8.0",
        latest_commit=None,
        update_available=True,
        channel="stable",
        install_mode="uv-tool",
    )


def _install_extras(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    extras: list[str],
    *,
    siblings: tuple[str, ...] = ("precursor-kanban",),
) -> None:
    _write_receipt(tmp_path, extras, siblings=siblings)
    monkeypatch.setattr(updates.sys, "prefix", str(tmp_path))
    monkeypatch.setenv("PRECURSOR_UPDATE_EXTRAS", "")
    config.get_settings.cache_clear()


def test_an_unresolvable_plugin_does_not_block_the_host_update(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The bug this guards: an index missing one optional plugin stranded the
    whole install on its old build."""
    _install_extras(monkeypatch, tmp_path, ["tray", "kanban"])
    calls = _record_installs(monkeypatch, fails="kanban")

    summary = updates.apply(_uv_tool_info())

    assert len(calls) == 2
    # The retry keeps everything the host itself needs …
    assert "precursor-ai[tray]" in calls[1]
    # … and the result says what was given up, rather than claiming success.
    assert "2026.8.0" in summary
    assert "kanban" in summary
    assert "precursor-kanban was not found" in summary


def test_a_failure_unrelated_to_the_plugin_still_fails(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Dropping the plugin must not turn a real breakage into a fake success."""
    _install_extras(monkeypatch, tmp_path, ["tray", "kanban"])
    calls = _record_installs(monkeypatch, fails="precursor-ai")

    with pytest.raises(updates.UpdateError, match="precursor-kanban was not found"):
        updates.apply(_uv_tool_info())
    assert len(calls) == 2  # tried, then gave up


def test_nothing_is_retried_when_nothing_is_droppable(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _install_extras(monkeypatch, tmp_path, ["tray"], siblings=())
    calls = _record_installs(monkeypatch, fails="precursor-ai")

    with pytest.raises(updates.UpdateError):
        updates.apply(_uv_tool_info())
    assert len(calls) == 1


def test_a_failed_command_leads_with_the_reason_not_the_command() -> None:
    """A tray notification truncates, so the command must not come first — that
    is what left "updating failed" as the only visible signal."""
    # Raw UTF-8 bytes, as uv writes them whatever the console code page is —
    # which is also what the decoding has to survive on Windows.
    script = (
        "import sys; sys.stderr.buffer.write("
        "'\\u00d7 No solution found:\\n\\u2570\\u2500\\u25b6 Because precursor-kanban\\n"
        "    was not found in the registry.\\n'.encode('utf-8')); sys.exit(1)"
    )
    url = "https://github.com/o/r/releases/download/nightly/precursor_ai-1-py3-none-any.whl"

    with pytest.raises(updates.UpdateError) as caught:
        updates._run([sys.executable, "-c", script, f"precursor-ai[kanban] @ {url}"])

    message = str(caught.value)
    assert message.startswith("No solution found: Because precursor-kanban was not found")
    # The command is still there, but with the URL collapsed to its filename.
    assert "…/precursor_ai-1-py3-none-any.whl" in message
    assert "exited 1" in message


# --- out-of-tree plugins ----------------------------------------------------
#
# A plugin that ships from its own repository has no extra in core's metadata to
# be named by, so uv's receipt is the only record that it was ever asked for.
# `uv tool install` rebuilds the environment from its arguments, which makes
# re-stating those siblings the whole of "the install persists".


def test_sibling_distributions_are_read_from_the_receipt(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _write_receipt(tmp_path, ["tray"], siblings=("precursor-kanban", "precursor-notes"))
    monkeypatch.setattr(updates.sys, "prefix", str(tmp_path))
    assert updates.installed_plugins() == ("precursor-kanban", "precursor-notes")


def test_an_update_reinstalls_out_of_tree_plugins(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The bug this guards: `precursor service update` rebuilt the environment
    from the extras alone, so every plugin installed with `--with` — which is
    every plugin that lives outside this repository — was silently uninstalled
    on each update."""
    _install_extras(monkeypatch, tmp_path, ["tray"], siblings=("precursor-notes",))
    calls = _record_installs(monkeypatch, fails=None)

    updates.apply(_uv_tool_info())

    assert len(calls) == 1
    assert calls[0].count("--with") == 1
    assert "precursor-notes" in calls[0]


def test_an_update_compiles_bytecode_during_the_install(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Otherwise the first start after the update compiles every module serially:
    over a minute on Windows (#713)."""
    _install_extras(monkeypatch, tmp_path, ["tray"])
    calls = _record_installs(monkeypatch, fails=None)

    updates.apply(_uv_tool_info())

    assert calls and calls[0][:5] == [
        calls[0][0],
        "tool",
        "install",
        "--force",
        "--compile-bytecode",
    ]


def test_a_same_commit_wheel_supersedes_the_plain_name(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """Both sources naming one distribution must install it once, from the
    pinned wheel — a nightly host paired with a PyPI plugin is the mismatch
    publishing them together exists to avoid."""
    _install_extras(monkeypatch, tmp_path, ["tray"], siblings=("precursor-kanban",))
    calls = _record_installs(monkeypatch, fails=None)
    wheel = "https://example.invalid/nightly/precursor_kanban-2026.9-py3-none-any.whl"

    updates.apply(replace(_uv_tool_info(), extra_wheel_urls=(wheel,)))

    assert calls[0].count("--with") == 1
    assert wheel in calls[0]
    assert "precursor-kanban" not in calls[0]


def test_a_plugin_the_index_cannot_serve_does_not_strand_the_host(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A sibling is optional by construction, exactly like a plugin extra: an
    updated host missing one board beats no update at all."""
    _install_extras(monkeypatch, tmp_path, ["tray"], siblings=("precursor-notes",))
    calls = _record_installs(monkeypatch, fails="precursor-notes")

    summary = updates.apply(_uv_tool_info())

    assert len(calls) == 2
    assert "--with" not in calls[1]
    assert "precursor-ai[tray]" in calls[1]
    assert "precursor-notes" in summary


# --- Windows: the update finishes outside the environment it replaces ---------


def test_only_a_windows_tool_install_updates_out_of_process() -> None:
    assert _applies_out_of_process(_uv_tool_info()) is (os.name == "nt")
    source = replace(_uv_tool_info(), install_mode="source")
    assert _applies_out_of_process(source) is False


def test_the_updaters_result_is_read_once(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    from precursor.backend import instances

    # Shared by every instance: whichever ran the update, the tray reads it.
    monkeypatch.setattr(instances, "root", lambda: tmp_path)
    assert updates.take_windows_update_result() is None
    (tmp_path / updates.WINDOWS_UPDATE_RESULT).write_text('{"ok": true}', encoding="utf-8")
    assert updates.take_windows_update_result() == {"ok": True}
    assert updates.take_windows_update_result() is None


def _windows_hand_off(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> tuple[list[str], list[list[str]]]:  # pragma: no cover - Windows-only path
    """A running app and tray under a Windows hand-off: what was stopped, what was spawned."""
    from precursor.backend import supervisor, supervisor_fleet, tray, winproc

    monkeypatch.setattr(updates, "applies_out_of_process", _applies_out_of_process)
    # Held until the process exits: kept out of the shared registry root, where
    # every later test (the tray's among them) would see an update running.
    monkeypatch.setattr(supervisor_fleet, "update_lock_path", lambda: tmp_path / "update.lock")
    monkeypatch.setenv("PRECURSOR_DATA_DIR", str(tmp_path / "data"))
    _install_extras(monkeypatch, tmp_path, ["tray", "kanban"])
    monkeypatch.setattr(updates.shutil, "which", lambda _name: "C:/uv/uv.exe")
    stopped: list[str] = []
    ran = supervisor.RuntimeState(
        pid=1,
        host="127.0.0.1",
        port=8123,
        url="http://127.0.0.1:8123/",
        version="2026.9.1",
        started_at="",
        log_file="",
    )
    monkeypatch.setattr(
        supervisor, "status", lambda *_a, **_k: supervisor.Status(running=True, state=ran)
    )
    monkeypatch.setattr(supervisor, "stop", lambda **_k: stopped.append("app") or True)
    monkeypatch.setattr(tray, "stop_running", lambda: stopped.append("tray") or True)
    spawned: list[list[str]] = []
    monkeypatch.setattr(winproc, "spawn_detached", lambda argv, **_kw: spawned.append(argv))
    return stopped, spawned


@pytest.mark.skipif(os.name != "nt", reason="Windows update hand-off")
def test_a_windows_update_stops_everything_and_hands_off(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:  # pragma: no cover - Windows-only path
    stopped, spawned = _windows_hand_off(monkeypatch, tmp_path)

    message = updates.apply(_uv_tool_info())

    assert stopped == ["app", "tray"]
    assert "background" in message
    [argv] = spawned
    assert argv[1] == "-I"
    helper, job_file = Path(argv[2]), Path(argv[3])
    assert "import precursor" not in helper.read_text(encoding="utf-8")
    job = json.loads(job_file.read_text(encoding="utf-8"))
    assert job["wait_pids"] == [os.getpid()]
    # The plugin-less retry rides along, as it does in-process.
    assert len(job["commands"]) == 2
    assert "kanban" in job["summaries"][1]
    [app_command] = job["app_commands"]  # one per instance that was running
    # Named explicitly, and back where it ran.
    assert app_command[-8:] == [
        "--instance",
        "default",
        "service",
        "start",
        "--host",
        "127.0.0.1",
        "--port",
        "8123",
    ]
    assert job["tray_command"][-3:] == ["--instance", "default", "tray"]


def test_the_helpers_tray_restart_selects_default() -> None:
    cmd = ["pythonw.exe", "-P", "-m", "precursor.backend", "tray"]
    assert updates._default_scoped(cmd) == [
        "pythonw.exe",
        "-P",
        "-m",
        "precursor.backend",
        "--instance",
        "default",
        "tray",
    ]


def _holders(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, scans: list[list[int]]) -> list[int]:
    """Fake process table: each scan lists the pids still running from the environment.

    Returns the pids ``kill_tree`` was asked to stop. The clock is faked, so a
    holder that never goes costs no real waiting.
    """
    from precursor.backend import winproc

    inside = str(tmp_path / "Scripts" / "pythonw.exe")
    killed: list[int] = []
    pending = list(scans)

    def table() -> list[winproc.ProcessInfo]:
        pids = pending.pop(0) if len(pending) > 1 else pending[0]
        return [winproc.ProcessInfo(pid, 1, inside) for pid in pids]

    clock = [0.0]
    monkeypatch.setattr(updates.sys, "prefix", str(tmp_path))
    monkeypatch.setattr(winproc, "processes", table)
    monkeypatch.setattr(winproc, "kill_tree", killed.append)
    monkeypatch.setattr(updates.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(updates.time, "sleep", lambda s: clock.__setitem__(0, clock[0] + s))
    return killed


def test_stopping_the_environments_users_kills_them(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    killed = _holders(monkeypatch, tmp_path, [[20, 21], []])
    updates._stop_environment_users()
    assert killed == [20, 21]


def test_stopping_the_environments_users_waits_for_a_slow_exit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    killed = _holders(monkeypatch, tmp_path, [[20], [20], [20], []])
    updates._stop_environment_users()
    assert killed == [20]


def test_stopping_the_environments_users_refuses_when_one_stays(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _holders(monkeypatch, tmp_path, [[20]])
    with pytest.raises(updates.UpdateError, match=r"pythonw\.exe \(pid 20\).*not started"):
        updates._stop_environment_users()


def test_stopping_nothing_is_fine_when_nothing_runs_there(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    killed = _holders(monkeypatch, tmp_path, [[]])
    updates._stop_environment_users()
    assert killed == []


@pytest.mark.skipif(os.name != "nt", reason="Windows update hand-off")
def test_a_holder_that_stays_aborts_the_update_and_restores_what_stopped(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:  # pragma: no cover - Windows-only path
    from precursor.backend import autostart, supervisor_fleet

    _, spawned = _windows_hand_off(monkeypatch, tmp_path)
    restarted: list[str] = []
    monkeypatch.setattr(
        supervisor_fleet, "start_as_before", lambda stopped: restarted.append("app") or []
    )
    monkeypatch.setattr(autostart, "launch", lambda unit: restarted.append("tray"))
    # Held until the process exits, so an earlier hand-off test may own it.
    monkeypatch.setattr(supervisor_fleet, "hold_update_until_exit", lambda: lambda: None)
    _holders(monkeypatch, tmp_path, [[20]])

    with pytest.raises(updates.UpdateError, match="pid 20"):
        updates.apply(_uv_tool_info())

    assert spawned == []  # uv never started
    assert restarted == ["app", "tray"]

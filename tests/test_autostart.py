"""Login-item generation, and the CLI dispatch that must not disturb dev flows.

The autostart units are what actually run Precursor after a reboot, so the parts
worth pinning are the ones that silently break there: an argv the login manager
can resolve, a working directory that isn't ``/``, and — since the app and the
tray are separate processes — two units that never collide.
"""

from __future__ import annotations

import plistlib
import subprocess
import sys
from pathlib import Path

import pytest

from precursor.backend import autostart, config, supervisor


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("PRECURSOR_DATA_DIR", str(tmp_path / "data"))
    config.get_settings.cache_clear()
    yield
    config.get_settings.cache_clear()


def test_launch_command_prefers_the_console_script(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(autostart.shutil, "which", lambda name: f"/opt/bin/{name}")
    assert autostart._launch_command(autostart.APP) == [
        "/opt/bin/precursor-ai",
        "service",
        "start",
        "--foreground",
    ]
    assert autostart._launch_command(autostart.TRAY) == ["/opt/bin/precursor-ai", "tray"]


def test_launch_command_falls_back_to_the_module(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(autostart.shutil, "which", lambda _name: None)
    cmd = autostart._launch_command(autostart.APP)
    # A login item gets a minimal PATH, so the fallback must be absolute.
    assert cmd[0] == sys.executable
    assert cmd[1:] == ["-m", "precursor.backend", "service", "start", "--foreground"]


def test_the_app_keeps_its_original_identifiers() -> None:
    """Renaming the app's unit on upgrade would orphan the one already loaded."""
    assert autostart.APP.label == autostart.LAUNCHD_LABEL
    assert autostart.APP.systemd_name == autostart.SYSTEMD_UNIT


def test_the_two_units_never_collide() -> None:
    labels = {unit.label for unit in autostart.UNITS}
    systemd = {unit.systemd_name for unit in autostart.UNITS}
    windows = {unit.windows_name for unit in autostart.UNITS}
    assert len(labels) == len(systemd) == len(windows) == len(autostart.UNITS)


def test_units_land_on_distinct_paths() -> None:
    paths = {str(autostart._target_path(unit)) for unit in autostart.UNITS}
    assert len(paths) == len(autostart.UNITS)


def test_unit_lookups_never_touch_the_developers_real_login_items() -> None:
    """The suite must not be able to reach the machine's actual login items.

    No env var isolates these — launchd reads ``~/Library/LaunchAgents`` and
    systemd ``~/.config/systemd/user``, both global to the user account. That is
    not a theoretical leak: ``supervisor.stop()`` asks ``managed_unit()`` whether
    a *controllable* login item owns the instance, so a supervisor test with a
    perfectly isolated data dir still `launchctl bootout`-ed the developer's real
    Precursor — and a booted-out job does not come back, because KeepAlive can
    only restart one that is still loaded. Running the tests killed the running
    app.

    ``conftest`` redirects the single chokepoint; this fails if that is ever
    removed.
    """
    for unit in autostart.UNITS:
        path = autostart._target_path(unit)
        assert path is not None
        assert Path.home() not in path.parents, f"{unit.key} resolves under the real home"

    # …and the consequence that actually mattered: nothing looks installed, so
    # `managed_unit()` never hands the real service manager a unit to stop.
    assert autostart.info(autostart.APP).installed is False
    assert supervisor.managed_unit() is None


def test_launchd_plist_is_well_formed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(autostart.shutil, "which", lambda name: f"/opt/bin/{name}")
    path = tmp_path / "agent.plist"
    autostart._write_launchd(autostart.APP, path)

    plist = plistlib.loads(path.read_bytes())
    assert plist["Label"] == autostart.LAUNCHD_LABEL
    assert plist["RunAtLoad"] is True
    assert plist["ProgramArguments"][0] == "/opt/bin/precursor-ai"
    # launchd starts agents with cwd=/, so an explicit writable one is required.
    assert plist["WorkingDirectory"] == str(supervisor.working_dir())
    assert "PATH" in plist["EnvironmentVariables"]
    # A clean exit must not be restarted: that's how the app yields to a live
    # instance, and how "Quit tray" stays quit.
    assert plist["KeepAlive"] == {"SuccessfulExit": False}


def test_launchd_units_log_to_separate_files(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(autostart.shutil, "which", lambda name: f"/opt/bin/{name}")
    logs = set()
    for unit in autostart.UNITS:
        path = tmp_path / f"{unit.key}.plist"
        autostart._write_launchd(unit, path)
        plist = plistlib.loads(path.read_bytes())
        logs.add(plist["StandardErrorPath"])
    assert len(logs) == len(autostart.UNITS)


def test_systemd_unit_is_well_formed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(autostart.shutil, "which", lambda name: f"/opt/bin/{name}")
    path = tmp_path / "precursor.service"
    autostart._write_systemd(autostart.APP, path)

    text = path.read_text(encoding="utf-8")
    assert "ExecStart=/opt/bin/precursor-ai service start --foreground" in text
    assert "WantedBy=default.target" in text  # a *user* unit, not a system daemon
    assert f"WorkingDirectory={supervisor.working_dir()}" in text


@pytest.mark.parametrize("writer", ["_write_systemd", "_write_launchd"])
def test_a_unit_never_names_a_working_directory_that_is_missing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, writer: str
) -> None:
    """A first install on a free port has written nothing to the data dir yet.

    systemd then refused to start the unit (status=200/CHDIR) before Precursor
    ever ran, so the log the installer pointed at didn't exist either.
    """
    monkeypatch.setattr(config, "is_source_checkout", lambda: False)
    monkeypatch.setattr(autostart.shutil, "which", lambda name: f"/opt/bin/{name}")
    cwd = supervisor.working_dir()
    assert not cwd.exists()

    getattr(autostart, writer)(autostart.APP, tmp_path / "units" / "unit")
    assert cwd.is_dir()


@pytest.mark.parametrize(
    ("kind", "env", "expected"),
    [
        ("systemd", {}, False),
        ("systemd", {"DISPLAY": ":0"}, True),
        ("systemd", {"WAYLAND_DISPLAY": "wayland-0"}, True),
        ("launchd", {}, True),
        ("registry", {}, True),
    ],
)
def test_the_tray_needs_a_desktop_to_appear_on(
    monkeypatch: pytest.MonkeyPatch, kind: str, env: dict[str, str], expected: bool
) -> None:
    from precursor.backend import tray

    monkeypatch.setattr(autostart, "_kind", lambda: kind)
    monkeypatch.setattr(tray, "gui_available", lambda: True)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert autostart.graphical_session() is expected
    assert autostart.tray_supported() is expected


@pytest.mark.parametrize(
    ("returncode", "stdout", "expected"),
    [(0, "yes\n", True), (0, "no\n", False), (1, "", None), (0, "garbage", None)],
)
def test_lingering_reads_loginctl(
    monkeypatch: pytest.MonkeyPatch, returncode: int, stdout: str, expected: bool | None
) -> None:
    monkeypatch.setattr(autostart, "_kind", lambda: "systemd")
    monkeypatch.setattr(autostart.os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setattr(
        autostart.subprocess,
        "run",
        lambda argv, **_kw: subprocess.CompletedProcess(argv, returncode, stdout, ""),
    )
    assert autostart.lingering() is expected


def test_lingering_is_unknown_without_loginctl(monkeypatch: pytest.MonkeyPatch) -> None:
    def _missing(*_args: object, **_kwargs: object) -> None:
        raise FileNotFoundError("loginctl")

    monkeypatch.setattr(autostart, "_kind", lambda: "systemd")
    monkeypatch.setattr(autostart.os, "getuid", lambda: 1000, raising=False)
    monkeypatch.setattr(autostart.subprocess, "run", _missing)
    assert autostart.lingering() is None


def test_lingering_does_not_apply_outside_systemd(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(autostart, "_kind", lambda: "launchd")
    monkeypatch.setattr(
        autostart.subprocess, "run", lambda *_a, **_kw: pytest.fail("asked loginctl")
    )
    assert autostart.lingering() is None


def test_info_reports_not_installed_for_a_missing_unit(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(autostart, "_target_path", lambda _unit: tmp_path / "nope")
    info = autostart.info()
    assert info.supported is True
    assert info.installed is False


def test_a_checkout_runs_from_the_repo_root(monkeypatch: pytest.MonkeyPatch) -> None:
    """The default DB URL is relative in a checkout, so cwd picks the database.

    Anchoring the supervised instance anywhere else would silently give it a
    different database than `uv run precursor` uses in the same clone.
    """
    monkeypatch.setattr(config, "is_source_checkout", lambda: True)
    root = supervisor.working_dir()
    assert (root / "pyproject.toml").is_file()
    assert (root / "frontend" / "package.json").is_file()


def test_an_installed_build_runs_from_its_data_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(config, "is_source_checkout", lambda: False)
    monkeypatch.setenv("PRECURSOR_DATA_DIR", str(tmp_path / "data"))
    config.get_settings.cache_clear()
    assert supervisor.working_dir() == (tmp_path / "data").resolve()


def test_install_registers_the_tray_by_default() -> None:
    from precursor.backend.service_cli import build_parser

    assert build_parser().parse_args(["install"]).tray is True
    assert build_parser().parse_args(["install", "--no-tray"]).tray is False


def test_service_subcommand_does_not_shadow_the_normal_parser() -> None:
    """`precursor` / `precursor --dev` must keep parsing exactly as before."""
    from precursor.backend.service_cli import build_parser

    args = build_parser().parse_args(["start", "--port", "9100"])
    assert args.port == 9100
    assert args.foreground is False

    # And the flat launcher parser is untouched by the new sub-commands.
    from precursor.backend.__main__ import main as launcher_main

    assert callable(launcher_main)


# --- unload-then-load must not race (Bootstrap failed: 5) ---------------------
#
# `launchctl bootout` signals the job and returns; it does not wait for the
# process to die. Precursor's own shutdown is a graceful uvicorn one taking a
# couple of seconds, so `install()` used to bootstrap the same label while
# launchd still had the old job — reported as the opaque "Bootstrap failed: 5:
# Input/output error". The damage wasn't the message: the old job was already
# booted out, so re-running `precursor service install` over a *running* login
# item uninstalled it.


class _FakeLaunchctl:
    """A launchd that keeps a job alive for ``linger`` polls after bootout.

    ``linger=None`` means it never lets go, which is how the timeout path is
    exercised without a real wait.
    """

    def __init__(self, *, loaded: bool = True, linger: int | None = 0) -> None:
        self.loaded = loaded
        self._linger = linger
        self.calls: list[str] = []
        self.bootstrapped_while_loaded = False
        self._unloading = False

    def run(self, cmd: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        verb = cmd[1] if cmd[:1] == ["launchctl"] else cmd[0]
        self.calls.append(verb)
        if verb == "bootout":
            # Asks the job to stop, and returns before it has.
            self._unloading = True
            return subprocess.CompletedProcess(cmd, 0 if self.loaded else 3, stdout="", stderr="")
        if verb == "print":
            if not self.loaded:
                return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")
            if not self._unloading:
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            if self._linger is None or self._linger > 0:
                if self._linger is not None:
                    self._linger -= 1
                return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
            self.loaded = False
            return subprocess.CompletedProcess(cmd, 1, stdout="", stderr="")
        if verb == "bootstrap":
            if self.loaded:
                self.bootstrapped_while_loaded = True
                return subprocess.CompletedProcess(
                    cmd, 5, stdout="", stderr="Bootstrap failed: 5: Input/output error"
                )
            self.loaded = True
            self._unloading = False
            return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(cmd, 0, stdout="", stderr="")


@pytest.fixture
def _darwin(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(autostart.sys, "platform", "darwin")
    # Absent on Windows, where the suite also runs these launchd simulations.
    monkeypatch.setattr(autostart.os, "getuid", lambda: 501, raising=False)
    monkeypatch.setattr(autostart.time, "sleep", lambda _s: None)
    monkeypatch.setattr(autostart.shutil, "which", lambda name: f"/opt/bin/{name}")


@pytest.mark.parametrize("unit", autostart.UNITS, ids=lambda unit: unit.key)
@pytest.mark.parametrize("fmt", [plistlib.FMT_XML, plistlib.FMT_BINARY])
def test_install_leaves_an_unchanged_loaded_job_alone(
    monkeypatch: pytest.MonkeyPatch, _darwin: None, unit: autostart.Unit, fmt: plistlib.PlistFormat
) -> None:
    fake = _FakeLaunchctl(loaded=False)
    monkeypatch.setattr(autostart.subprocess, "run", fake.run)
    autostart.install(unit)
    path = autostart._target_path(unit)
    assert path is not None
    content = plistlib.dumps(plistlib.loads(path.read_bytes()), fmt=fmt, sort_keys=False)
    path.write_bytes(content)
    before = path.stat()
    fake.calls.clear()

    installed = autostart.install(unit)

    assert installed.installed is True
    assert installed.unit == unit.key
    assert installed.kind == "launchd"
    assert fake.calls == ["print"]
    assert fake.loaded is True
    assert path.read_bytes() == content
    assert path.stat().st_mtime_ns == before.st_mtime_ns
    assert path.stat().st_ino == before.st_ino


@pytest.mark.parametrize("unit", autostart.UNITS, ids=lambda unit: unit.key)
def test_install_reloads_an_unchanged_but_unloaded_job(
    monkeypatch: pytest.MonkeyPatch, _darwin: None, unit: autostart.Unit
) -> None:
    path = autostart._target_path(unit)
    assert path is not None
    autostart._write_launchd(unit, path)
    before = path.stat()
    fake = _FakeLaunchctl(loaded=False)
    monkeypatch.setattr(autostart.subprocess, "run", fake.run)

    assert autostart.install(unit).installed is True

    assert fake.calls[-1] == "bootstrap"
    assert fake.loaded is True
    assert path.stat().st_mtime_ns == before.st_mtime_ns


@pytest.mark.parametrize("unit", autostart.UNITS, ids=lambda unit: unit.key)
@pytest.mark.parametrize("change", ["command", "environment", "working-directory"])
def test_install_replaces_a_changed_loaded_job(
    monkeypatch: pytest.MonkeyPatch, _darwin: None, unit: autostart.Unit, change: str
) -> None:
    path = autostart._target_path(unit)
    assert path is not None
    autostart._write_launchd(unit, path)
    desired = plistlib.loads(path.read_bytes())
    old = dict(desired)
    if change == "command":
        old["ProgramArguments"] = ["/old/bin/precursor-ai", *unit.args]
    elif change == "environment":
        old["EnvironmentVariables"] = {"PATH": "/old/bin"}
    else:
        old["WorkingDirectory"] = "/old/data"
    path.write_bytes(plistlib.dumps(old))
    fake = _FakeLaunchctl(loaded=True, linger=3)
    monkeypatch.setattr(autostart.subprocess, "run", fake.run)

    assert autostart.install(unit).installed is True

    assert fake.calls[0] == "bootout"
    assert fake.calls[-1] == "bootstrap"
    assert fake.bootstrapped_while_loaded is False
    assert fake.loaded is True
    assert plistlib.loads(path.read_bytes()) == desired


@pytest.mark.parametrize("content", [b"not a plist", b"<plist/>", b"<?xml broken"])
def test_install_repairs_a_malformed_plist(
    monkeypatch: pytest.MonkeyPatch, _darwin: None, content: bytes
) -> None:
    path = autostart._target_path(autostart.APP)
    assert path is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    fake = _FakeLaunchctl(loaded=False)
    monkeypatch.setattr(autostart.subprocess, "run", fake.run)

    assert autostart.install().installed is True

    assert plistlib.loads(path.read_bytes())["Label"] == autostart.APP.label
    assert fake.loaded is True


def test_install_waits_for_the_old_job_before_loading_the_new_one(
    monkeypatch: pytest.MonkeyPatch, _darwin: None
) -> None:
    """The regression: re-installing over a running login item must not fail —
    and above all must not leave the unit unregistered."""
    fake = _FakeLaunchctl(loaded=True, linger=8)
    monkeypatch.setattr(autostart.subprocess, "run", fake.run)

    autostart.install(autostart.APP)

    assert fake.bootstrapped_while_loaded is False, fake.calls
    assert fake.loaded is True
    # It polled rather than guessing at a fixed sleep.
    assert fake.calls.count("print") >= 8


def test_install_over_nothing_does_not_wait(monkeypatch: pytest.MonkeyPatch, _darwin: None) -> None:
    """A first install has no job to outlive; one probe settles it."""
    fake = _FakeLaunchctl(loaded=False)
    monkeypatch.setattr(autostart.subprocess, "run", fake.run)

    autostart.install(autostart.APP)

    assert fake.calls.count("print") == 1
    assert fake.calls[-1] == "bootstrap"


def test_a_job_that_never_unloads_still_reports_launchds_own_error(
    monkeypatch: pytest.MonkeyPatch, _darwin: None
) -> None:
    """Guessing at a failure here would replace launchd's diagnosis with ours."""
    fake = _FakeLaunchctl(loaded=True, linger=None)
    monkeypatch.setattr(autostart.subprocess, "run", fake.run)
    monkeypatch.setattr(autostart, "_UNLOAD_TIMEOUT_SECONDS", 0.0)

    with pytest.raises(autostart.AutostartError, match="Bootstrap failed: 5"):
        autostart.install(autostart.APP)

    assert fake.bootstrapped_while_loaded is True


def test_stopping_a_unit_waits_for_it_to_be_gone(
    monkeypatch: pytest.MonkeyPatch, _darwin: None
) -> None:
    """`supervisor.restart` stops then starts; "stopped" has to mean the port is
    actually free, or the new process inherits a busy one."""
    fake = _FakeLaunchctl(loaded=True, linger=3)
    monkeypatch.setattr(autostart.subprocess, "run", fake.run)

    autostart.stop_unit(autostart.APP)

    assert fake.loaded is False
    assert fake.calls[0] == "bootout"
    assert "print" in fake.calls


def test_uninstall_removes_the_plist_only_once_the_job_is_gone(
    monkeypatch: pytest.MonkeyPatch, _darwin: None
) -> None:
    fake = _FakeLaunchctl(loaded=True, linger=2)
    monkeypatch.setattr(autostart.subprocess, "run", fake.run)
    path = autostart._target_path(autostart.APP)
    assert path is not None
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"<plist/>")

    autostart.uninstall(autostart.APP)

    assert fake.loaded is False
    assert not path.exists()


# --- Windows: a Run entry that starts pythonw ---------------------------------
#
# The old Startup-folder `.cmd` ran the console script, so a terminal window sat
# on screen for as long as Precursor ran — and closing it killed the app.


def _fake_venv(tmp_path: Path, *, windowless: bool) -> Path:
    scripts = tmp_path / "Scripts"
    scripts.mkdir()
    (scripts / "python.exe").write_bytes(b"")
    if windowless:
        (scripts / "pythonw.exe").write_bytes(b"")
    return scripts


def test_the_windows_entry_runs_pythonw(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    scripts = _fake_venv(tmp_path, windowless=True)
    monkeypatch.setattr(autostart.sys, "executable", str(scripts / "python.exe"))

    assert autostart.windows_command(autostart.APP) == [
        str(scripts / "pythonw.exe"),
        # The working directory must never shadow the installed package.
        "-P",
        "-m",
        "precursor.backend",
        # Detached rather than --foreground: the entry only launches.
        "service",
        "start",
    ]
    assert autostart.windows_command(autostart.TRAY)[-1:] == ["tray"]


def test_the_windows_entry_quotes_the_interpreter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    scripts = _fake_venv(tmp_path, windowless=True)
    monkeypatch.setattr(autostart.sys, "executable", str(scripts / "python.exe"))
    assert autostart.windows_command_line(autostart.APP) == (
        f'"{scripts / "pythonw.exe"}" -P -m precursor.backend service start'
    )


def test_the_windows_entry_falls_back_to_the_interpreter(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    scripts = _fake_venv(tmp_path, windowless=False)
    monkeypatch.setattr(autostart.sys, "executable", str(scripts / "python.exe"))
    assert autostart.windows_command(autostart.APP)[0] == str(scripts / "python.exe")


def test_the_windows_entries_never_collide() -> None:
    values = {unit.windows_value for unit in autostart.UNITS}
    assert len(values) == len(autostart.UNITS)
    # Renaming the app's entry on upgrade would orphan the one already there.
    assert autostart.APP.windows_value == "Precursor"


windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows registry")


@windows_only
def test_the_suite_never_writes_the_real_run_key() -> None:  # pragma: no cover
    assert autostart._run_key() != autostart.WINDOWS_RUN_KEY


@windows_only
def test_a_windows_install_writes_the_run_entry_and_drops_the_old_script() -> (
    None
):  # pragma: no cover
    legacy = autostart._target_path(autostart.APP)
    assert legacy is not None
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text("@echo off\r\n", encoding="utf-8")

    installed = autostart.install(autostart.APP)

    assert autostart._run_value(autostart.APP) == autostart.windows_command_line(autostart.APP)
    assert not legacy.exists()
    assert installed.installed is True
    assert installed.kind == "registry"
    # A Run entry can't be asked to stop, so the supervisor keeps the process.
    assert installed.controllable is False
    assert supervisor.managed_unit() is None

    removed = autostart.uninstall(autostart.APP)
    assert autostart._run_value(autostart.APP) is None
    assert removed.installed is False


@windows_only
def test_a_leftover_startup_script_still_counts_until_removed() -> None:  # pragma: no cover
    legacy = autostart._target_path(autostart.TRAY)
    assert legacy is not None
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text("@echo off\r\n", encoding="utf-8")
    assert autostart.info(autostart.TRAY).installed is True
    autostart.uninstall(autostart.TRAY)
    assert not legacy.exists()
    assert autostart.info(autostart.TRAY).installed is False


def test_launching_a_unit_uses_the_login_item_command(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    spawned: list[list[str]] = []

    class _Proc:
        pass

    def _fake_popen(argv: list[str], **_kwargs: object) -> _Proc:
        spawned.append(argv)
        return _Proc()

    monkeypatch.setattr(autostart.subprocess, "Popen", _fake_popen)
    autostart.launch(autostart.TRAY)
    expected = (
        autostart.windows_command(autostart.TRAY)
        if sys.platform == "win32"
        else autostart._launch_command(autostart.TRAY)
    )
    assert spawned == [expected]


def _registry_entry(unit: autostart.Unit) -> autostart.AutostartInfo:
    return autostart.AutostartInfo(
        unit=unit.key, supported=True, installed=True, kind="registry", path="HKCU\\Run"
    )


def test_install_starts_what_a_run_entry_only_starts_at_login(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """launchd and systemd start units as they register them; a Run entry
    doesn't, so the CLI starts both itself — without waiting for a unit that
    was never going to start anything."""
    from precursor.backend import service_cli

    monkeypatch.setattr(autostart, "install", _registry_entry)
    monkeypatch.setattr(autostart, "tray_supported", lambda: True)
    monkeypatch.setattr(autostart, "lingering", lambda: None)
    launched: list[str] = []
    monkeypatch.setattr(autostart, "launch", lambda unit: launched.append(unit.key))
    monkeypatch.setattr(
        supervisor, "reserve_port", lambda **_kw: supervisor.PortReservation(port=8000)
    )
    monkeypatch.setattr(
        supervisor, "status", lambda *_a, **_k: supervisor.Status(running=False, state=None)
    )
    started: list[bool] = []
    monkeypatch.setattr(
        supervisor,
        "start",
        lambda **_kw: started.append(True) or supervisor.Status(running=False, state=None),
    )
    monkeypatch.setattr(
        service_cli.time, "sleep", lambda _s: pytest.fail("waited on a unit that starts nothing")
    )

    assert service_cli.main(["install"]) == 0
    assert launched == ["tray"]
    assert started == [True]


def test_a_headless_install_skips_the_tray_and_points_at_lingering(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Installed over SSH onto a server: no icon to show, no session to outlive."""
    from precursor.backend import service_cli, tray

    installed: list[str] = []

    def _install(unit: autostart.Unit) -> autostart.AutostartInfo:
        installed.append(unit.key)
        return autostart.AutostartInfo(
            unit=unit.key, supported=True, installed=True, kind="systemd", path="/u"
        )

    monkeypatch.setattr(autostart, "install", _install)
    monkeypatch.setattr(autostart, "_kind", lambda: "systemd")
    monkeypatch.setattr(autostart, "lingering", lambda: False)
    monkeypatch.setattr(tray, "gui_available", lambda: True)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    monkeypatch.setattr(
        supervisor, "reserve_port", lambda **_kw: supervisor.PortReservation(port=8000)
    )
    monkeypatch.setattr(
        supervisor, "status", lambda *_a, **_k: supervisor.Status(running=False, state=None)
    )
    monkeypatch.setattr(
        supervisor, "start", lambda **_kw: supervisor.Status(running=False, state=None)
    )
    monkeypatch.setattr(service_cli.time, "sleep", lambda _s: None)

    assert service_cli.main(["install"]) == 0
    out = capsys.readouterr().out
    assert installed == ["app"]
    assert "no graphical session" in out
    assert "loginctl enable-linger" in out


@pytest.mark.skipif(sys.platform != "win32", reason="Windows Run entries")
def test_uninstall_on_windows_stops_what_the_entries_started(
    monkeypatch: pytest.MonkeyPatch,
) -> None:  # pragma: no cover - Windows-only path
    """Nothing else will — and a running Precursor blocks `uv tool uninstall`."""
    from precursor.backend import service_cli, tray

    stopped: list[str] = []
    monkeypatch.setattr(supervisor, "stop", lambda **_k: stopped.append("app") or True)
    monkeypatch.setattr(tray, "stop_running", lambda: stopped.append("tray") or True)
    assert service_cli.main(["uninstall"]) == 0
    assert stopped == ["app", "tray"]

"""Several instances from one process: supervisor, login items, updates (#569)."""

from __future__ import annotations

import gc
import json
import os
import plistlib
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from precursor.backend import __main__ as entry
from precursor.backend import (
    autostart,
    config,
    instances,
    scoped_settings,
    service_cli,
    supervisor,
    supervisor_fleet,
    supervisor_ports,
)
from precursor.backend.services import update_prefs, updates
from tests.support import isolate_instances

_EXPORTED = (*instances.EXPORTED_VARS, "PRECURSOR_PORT")


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    root = isolate_instances(monkeypatch, tmp_path)
    monkeypatch.setenv("PRECURSOR_DATA_DIR", str(tmp_path / "default"))
    config.get_settings.cache_clear()
    yield root
    config.get_settings.cache_clear()


def _state(pid: int, port: int) -> supervisor.RuntimeState:
    return supervisor.RuntimeState(
        pid=pid,
        host="127.0.0.1",
        port=port,
        url=f"http://127.0.0.1:{port}/",
        version="2026.1.0",
        started_at="2026-01-01T00:00:00+00:00",
        log_file="/tmp/precursor.log",
    )


def _work() -> instances.Instance:
    work, _ = instances.add("work", port=9100)
    return work


# --- the supervisor, per instance ---------------------------------------------


def test_two_instances_keep_separate_state(tmp_path: Path) -> None:
    work = _work().settings()
    supervisor._write_state(_state(os.getpid(), 9100), work)

    assert supervisor.status(work).running is True
    assert supervisor.status().running is False
    assert Path(work.runtime_state_file).parent == Path(work.data_dir).resolve()
    assert supervisor._log_path(work).parent == Path(work.logs_dir)
    assert supervisor.instance_settings(work).port == 9100


def test_an_instances_settings_ignore_what_this_process_selected(tmp_path: Path) -> None:
    work = _work()
    default_before = instances.default_instance().settings().data_dir
    instances.select(["--instance", "work"])

    assert config.get_settings().data_dir == work.data_dir
    default = instances.default_instance().settings()
    assert default.instance == "default"
    assert default.data_dir != work.data_dir
    assert default.database_url != work.database_url
    # …and the selection is still in place afterwards.
    assert os.environ["PRECURSOR_INSTANCE"] == "work"
    assert default_before  # the default resolved before any selection, too


def test_defaults_settings_leave_this_processs_environment_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Another thread spawning a child meanwhile must still hand it `work`'s variables."""
    _work()
    instances.select(["--instance", "work"])
    monkeypatch.setenv("PRECURSOR_PORT", "9100")
    before = dict(os.environ)
    seen: list[dict[str, str]] = []
    real = scoped_settings._DotEnvSource._read_env_file

    def watching(self: Any, file_path: Path) -> Any:
        seen.append(dict(os.environ))
        return real(self, file_path)

    monkeypatch.setattr(scoped_settings._DotEnvSource, "_read_env_file", watching)
    env_file = instances.env_file_of(instances.default_instance())
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text("", encoding="utf-8")
    default = instances.default_instance().settings()
    assert seen == [before]
    assert (default.instance, default.port) == ("default", 8000)


def test_default_still_reads_its_own_env_for_what_work_exported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _work()
    env_file = instances.env_file_of(instances.default_instance())
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text(
        "PRECURSOR_PORT=8123\nPRECURSOR_DATABASE_URL=sqlite+aiosqlite:///elsewhere.db\n",
        encoding="utf-8",
    )
    instances.select(["--instance", "work"])
    monkeypatch.setenv("PRECURSOR_PORT", "9100")  # the port `work` bound
    default = instances.default_instance().settings()
    assert default.port == 8123
    assert default.database_url == "sqlite+aiosqlite:///elsewhere.db"


def test_defaults_env_references_skip_what_work_exported() -> None:
    _work()
    env_file = instances.env_file_of(instances.default_instance())
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text(
        "PRECURSOR_DATABASE_URL=${PRECURSOR_DATABASE_URL:-sqlite+aiosqlite:///fallback.db}\n",
        encoding="utf-8",
    )
    instances.select(["--instance", "work"])
    assert instances.default_instance().settings().database_url == "sqlite+aiosqlite:///fallback.db"


def test_the_child_gets_its_instances_variables_explicitly() -> None:
    work = _work()
    env = supervisor.child_env(work.settings())
    assert env["PRECURSOR_INSTANCE"] == "work"
    assert env["PRECURSOR_DATA_DIR"] == work.data_dir
    assert env["PRECURSOR_DATABASE_URL"] == work.database_url
    assert env["PRECURSOR_ENV_FILE"] == str(work.env_file)

    # From a process running as `work`, the default's child inherits none of it.
    instances.select(["--instance", "work"])
    default_env = supervisor.child_env(instances.default_instance().settings())
    assert "PRECURSOR_INSTANCE" not in default_env
    assert "PRECURSOR_ENV_FILE" not in default_env
    assert default_env["PRECURSOR_DATA_DIR"] != work.data_dir


def test_start_refuses_a_port_another_instance_owns(monkeypatch: pytest.MonkeyPatch) -> None:
    _work()
    monkeypatch.setattr(supervisor, "managed_unit", lambda *_a: None)
    with pytest.raises(supervisor.SupervisorError, match="belongs to the instance 'work'"):
        supervisor.start(port=9100)


def test_a_bump_skips_the_ports_of_other_instances(monkeypatch: pytest.MonkeyPatch) -> None:
    _work()
    busy = {9099}
    monkeypatch.setattr(entry, "_port_free", lambda _host, port: port not in busy)
    assert supervisor_ports.free_port("127.0.0.1", 9099) == 9101


def test_a_named_instance_drives_its_own_login_item(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    def _info(unit: autostart.Unit) -> autostart.AutostartInfo:
        seen.append(unit.label)
        return autostart.AutostartInfo(unit.key, True, True, "launchd")

    monkeypatch.setattr(autostart, "info", _info)
    assert supervisor.managed_unit() is autostart.APP
    work = _work().settings()
    unit = supervisor.managed_unit(work)
    assert unit == autostart.app_unit("work")
    assert seen[-1] == f"{autostart.LAUNCHD_LABEL}.work"


# --- login items ----------------------------------------------------------------


def test_login_item_names_per_instance() -> None:
    work = autostart.app_unit("work")
    assert work.label == f"{autostart.LAUNCHD_LABEL}.work"
    assert work.systemd_name == "precursor-work.service"
    assert work.windows_value == "Precursor work"
    assert work.args == ("--instance", "work", "service", "start", "--foreground")
    assert work.windows_args == ("--instance", "work", "service", "start")
    names = {u.label for u in (*autostart.UNITS, work)}
    assert len(names) == 3


def test_the_default_keeps_its_exact_names() -> None:
    """Renaming them would orphan the login item an existing install has."""
    default = autostart.app_unit("default")
    assert default is autostart.APP
    assert default.label == autostart.LAUNCHD_LABEL
    assert default.systemd_name == autostart.SYSTEMD_UNIT
    assert default.windows_value == "Precursor"
    assert default.windows_args == ("service", "start")
    assert autostart.TRAY.windows_value == "Precursor Tray"


def test_tray_is_not_an_instance_name() -> None:
    with pytest.raises(instances.InstanceError, match="reserved"):
        instances.add("tray")


def test_a_named_login_item_runs_in_its_own_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(config, "is_source_checkout", lambda: False)
    monkeypatch.setattr(autostart.shutil, "which", lambda name: f"/opt/bin/{name}")
    work = _work()
    path = tmp_path / "work.plist"
    autostart._write_launchd(autostart.app_unit("work"), path)

    plist = plistlib.loads(path.read_bytes())
    assert plist["Label"] == f"{autostart.LAUNCHD_LABEL}.work"
    assert plist["ProgramArguments"][1:3] == ["--instance", "work"]
    assert plist["WorkingDirectory"] == str(Path(work.data_dir).resolve())
    assert plist["StandardErrorPath"].startswith(str(Path(work.data_dir).resolve()))


def test_install_registers_the_selected_instances_unit(monkeypatch: pytest.MonkeyPatch) -> None:
    _work()
    instances.select(["--instance", "work"])
    installed: list[str] = []
    monkeypatch.setattr(
        supervisor, "reserve_port", lambda **_kw: supervisor.PortReservation(port=9100)
    )
    monkeypatch.setattr(
        autostart,
        "install",
        lambda unit: (
            installed.append(unit.label)
            or autostart.AutostartInfo(unit.key, True, True, "launchd", "/x")
        ),
    )
    monkeypatch.setattr(autostart, "tray_supported", lambda: True)
    monkeypatch.setattr(
        supervisor, "status", lambda *_a: supervisor.Status(True, _state(os.getpid(), 9100))
    )
    assert service_cli.main(["install"]) == 0
    assert installed == [f"{autostart.LAUNCHD_LABEL}.work", autostart.TRAY.label]


def test_uninstall_keeps_the_tray_while_another_instance_has_a_login_item(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _work()
    removed: list[str] = []
    monkeypatch.setattr(
        autostart,
        "uninstall",
        lambda unit: (
            removed.append(unit.label) or autostart.AutostartInfo(unit.key, True, False, "launchd")
        ),
    )
    monkeypatch.setattr(
        autostart,
        "info",
        lambda unit: autostart.AutostartInfo(unit.key, True, unit.instance == "work", "launchd"),
    )
    assert service_cli.main(["uninstall"]) == 0
    assert removed == [autostart.LAUNCHD_LABEL]

    monkeypatch.setattr(
        autostart, "info", lambda unit: autostart.AutostartInfo(unit.key, True, False, "launchd")
    )
    removed.clear()
    assert service_cli.main(["uninstall"]) == 0
    assert removed == [autostart.LAUNCHD_LABEL, autostart.TRAY.label]


# --- --all ------------------------------------------------------------------------


def test_status_all_json_is_a_list(capsys: pytest.CaptureFixture[str]) -> None:
    work = _work().settings()
    supervisor._write_state(_state(os.getpid(), 9100), work)
    assert service_cli.main(["status", "--all", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [(r["name"], r["running"], r["state"]) for r in rows] == [
        ("default", False, "stopped"),
        ("work", True, "running"),
    ]

    assert service_cli.main(["status", "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["running"] is False


def test_start_and_stop_all_act_on_every_instance(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    _work()
    started: list[str] = []
    stopped: list[str] = []

    def _start(**kw: object) -> supervisor.Status:
        cfg = kw["cfg"]
        assert isinstance(cfg, config.Settings)
        started.append(cfg.instance)
        if cfg.instance == "work":
            raise supervisor.SupervisorError("boom")
        return supervisor.Status(True, _state(1, cfg.port))

    def _stop(**kw: object) -> bool:
        cfg = kw["cfg"]
        assert isinstance(cfg, config.Settings)
        stopped.append(cfg.instance)
        return True

    monkeypatch.setattr(supervisor, "start", _start)
    monkeypatch.setattr(supervisor, "stop", _stop)
    assert service_cli.main(["start", "--all"]) == 1  # one failed, the other still started
    assert started == ["default", "work"]
    assert "work: error: boom" in capsys.readouterr().err

    assert service_cli.main(["stop", "--all"]) == 0
    assert stopped == ["default", "work"]
    assert service_cli.main(["start", "--all", "--port", "9000"]) == 1


# --- updates ---------------------------------------------------------------------


def test_an_update_restarts_exactly_the_running_instances(monkeypatch: pytest.MonkeyPatch) -> None:
    _work()
    instances.add("personal", port=9200)
    running = {"default", "work"}
    calls: list[str] = []

    def _status(cfg: config.Settings | None = None) -> supervisor.Status:
        assert cfg is not None
        live = cfg.instance in running
        # `work` was started on another port than its configured 9100.
        return supervisor.Status(live, _state(1, 9150) if live else None)

    def _stop(**kw: object) -> bool:
        cfg = kw["cfg"]
        assert isinstance(cfg, config.Settings)
        calls.append(f"stop {cfg.instance}")
        running.discard(cfg.instance)
        return True

    def _start(**kw: object) -> supervisor.Status:
        cfg = kw["cfg"]
        assert isinstance(cfg, config.Settings)
        calls.append(f"start {cfg.instance} {kw['host']}:{kw['port']}")
        return supervisor.Status(True, None)

    monkeypatch.setattr(supervisor, "status", _status)
    monkeypatch.setattr(supervisor, "stop", _stop)
    monkeypatch.setattr(supervisor, "start", _start)

    summary, outcomes = supervisor_fleet.while_stopped(lambda: calls.append("apply") or "done")
    assert summary == "done"
    assert calls == [
        "stop default",
        "stop work",
        "apply",
        "start default 127.0.0.1:9150",
        "start work 127.0.0.1:9150",
    ]
    assert [o.instance.name for o in outcomes] == ["default", "work"]


# Ctrl-C too: the previous build is likely intact.
@pytest.mark.parametrize("error", [RuntimeError("uv failed"), KeyboardInterrupt()])
def test_a_failed_update_still_brings_the_instances_back(
    monkeypatch: pytest.MonkeyPatch, error: BaseException
) -> None:
    started: list[str] = []
    monkeypatch.setattr(supervisor, "status", lambda *_a: supervisor.Status(True, _state(1, 8000)))
    monkeypatch.setattr(supervisor, "stop", lambda **_k: True)
    monkeypatch.setattr(
        supervisor,
        "start",
        lambda **kw: started.append(kw["cfg"].instance) or supervisor.Status(True, None),
    )

    def _fail() -> str:
        raise error

    with pytest.raises(type(error)):
        supervisor_fleet.while_stopped(_fail)
    assert started == ["default"]


def test_a_failed_update_reports_the_instances_left_down(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(supervisor, "status", lambda *_a: supervisor.Status(True, _state(1, 8000)))
    monkeypatch.setattr(supervisor, "stop", lambda **_k: True)

    def _refuse(**_k: object) -> supervisor.Status:
        raise supervisor.SupervisorError("port taken")

    def _fail() -> str:
        raise RuntimeError("uv failed")

    monkeypatch.setattr(supervisor, "start", _refuse)
    with pytest.raises(supervisor.SupervisorError, match=r"uv failed.*default: port taken") as err:
        supervisor_fleet.while_stopped(_fail)
    assert isinstance(err.value.__cause__, RuntimeError)


def test_concurrent_update_prefs_saves_keep_every_change() -> None:
    import threading

    errors: list[BaseException] = []

    def _save(key: str) -> None:
        try:
            update_prefs.save(**{key: key == "notifications_enabled"})
        except OSError as exc:  # the unlocked race: another save took the .tmp
            errors.append(exc)

    keys = ["checks_enabled", "notifications_enabled"] * 10
    threads = [threading.Thread(target=_save, args=(k,)) for k in keys]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    prefs = update_prefs.load()
    assert (prefs.checks_enabled, prefs.notifications_enabled) == (False, True)


def test_update_prefs_are_shared_and_read_the_old_file_once(_isolated: Path) -> None:
    legacy = Path(config.get_settings().data_dir) / "update-prefs.json"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text(json.dumps({"checks_enabled": False}), encoding="utf-8")
    assert update_prefs.load().checks_enabled is False

    update_prefs.save(notifications_enabled=True)
    shared = json.loads((_isolated / "update-prefs.json").read_text(encoding="utf-8"))
    assert shared["checks_enabled"] is False
    assert shared["notifications_enabled"] is True

    # Every instance reads the shared file from now on.
    _work()
    instances.select(["--instance", "work"])
    assert update_prefs.load().notifications_enabled is True


def test_a_named_instance_env_gives_no_update_channel_of_its_own() -> None:
    work = _work()
    Path(work.env_file).write_text("PRECURSOR_UPDATE_CHANNEL=nightly\n", encoding="utf-8")
    instances.select(["--instance", "work"])
    assert update_prefs.load().channel == "stable"


def test_an_empty_channel_in_defaults_env_follows_the_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PRECURSOR_UPDATE_CHANNEL", raising=False)
    env_file = instances.env_file_of(instances.default_instance())
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text("PRECURSOR_UPDATE_CHANNEL=\n", encoding="utf-8")
    monkeypatch.setattr(updates, "__version__", "2026.7.1.dev3")
    assert update_prefs.load().channel is None
    assert updates.default_channel() == "nightly"


def test_a_database_too_new_names_its_instance() -> None:
    from precursor.backend import db

    _work()
    instances.select(["--instance", "work"])
    assert "'work' instance" in str(db.DatabaseNewerThanAppError("abc123"))


def test_an_instances_settings_keep_a_database_its_env_file_sets() -> None:
    work = _work()
    with work.env_file.open("a", encoding="utf-8") as handle:
        handle.write("PRECURSOR_DATABASE_URL=postgresql+asyncpg://u:p@localhost/work\n")
    assert work.settings().database_url == "postgresql+asyncpg://u:p@localhost/work"


# --- review round ------------------------------------------------------------------


def test_the_callers_port_does_not_leak_into_another_instance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _work()
    monkeypatch.setenv("PRECURSOR_PORT", "8000")  # the default's own override
    work = instances.find("work")
    assert work is not None
    assert work.settings().port == 9100
    assert supervisor_ports.port_is_pinned(work.settings()) is True  # by its .env
    assert supervisor_ports.port_is_pinned() is True  # the env pins the caller's

    # A named caller's inherited port is not the default's either.
    instances.select(["--instance", "work"])
    monkeypatch.setenv("PRECURSOR_PORT", "9100")
    assert instances.default_instance().settings().port == 8000
    assert os.environ["PRECURSOR_PORT"] == "9100"


def test_a_login_item_failure_does_not_stop_the_others(monkeypatch: pytest.MonkeyPatch) -> None:
    _work()

    def _start(**kw: object) -> supervisor.Status:
        cfg = kw["cfg"]
        assert isinstance(cfg, config.Settings)
        if cfg.instance == "default":
            raise autostart.AutostartError("launchctl said no")
        return supervisor.Status(True, None)

    monkeypatch.setattr(supervisor, "start", _start)
    outcomes = supervisor_fleet.start()
    assert [(o.instance.name, o.error) for o in outcomes] == [
        ("default", "launchctl said no"),
        ("work", None),
    ]
    assert supervisor_fleet.failures(outcomes) == "default: launchctl said no"


def test_another_program_on_a_stopped_instances_port_does_not_block_an_update(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _work()
    monkeypatch.setattr(instances, "port_in_use", lambda port: port == 9100)
    summary, outcomes = supervisor_fleet.while_stopped(lambda: "done")
    assert (summary, outcomes) == ("done", [])


def test_an_update_that_cannot_apply_stops_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    info = updates.UpdateInfo("1", None, "2", None, True, "stable", "wheel")
    monkeypatch.setattr(updates, "check", lambda **_k: info)

    def _must_not_stop() -> list[object]:
        raise AssertionError("stopped the instances for an update that can't apply")

    monkeypatch.setattr(supervisor_fleet, "stop_running", _must_not_stop)
    assert service_cli.main(["update"]) == 1


def test_a_second_update_is_refused_while_one_runs() -> None:
    with (
        supervisor_fleet.one_update(),
        pytest.raises(supervisor.SupervisorError, match="already running"),
    ):
        supervisor_fleet.while_stopped(lambda: "done")
    assert supervisor_fleet.while_stopped(lambda: "done")[0] == "done"

    # The Windows update keeps it until its helper takes over, past the return
    # of the function that took it.
    def _apply_out_of_process() -> Callable[[], None]:
        return supervisor_fleet.hold_update_until_exit()

    release = _apply_out_of_process()
    gc.collect()
    with pytest.raises(supervisor.SupervisorError, match="already running"):
        supervisor_fleet.while_stopped(lambda: "done")
    release()
    assert supervisor_fleet.while_stopped(lambda: "done")[0] == "done"


def test_an_instance_with_a_login_item_is_not_removed(monkeypatch: pytest.MonkeyPatch) -> None:
    _work()
    monkeypatch.setattr(
        autostart,
        "info",
        lambda unit: autostart.AutostartInfo(unit.key, True, unit.instance == "work", "launchd"),
    )
    with pytest.raises(instances.InstanceError, match="service uninstall"):
        instances.remove("work")
    assert instances.find("work") is not None


def test_a_claimed_data_dir_blocks_a_second_start_and_an_update(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    work = _work()
    monkeypatch.setattr(instances, "data_dir_in_use", lambda d: d == work.data_dir)
    with pytest.raises(supervisor.SupervisorError, match="Another Precursor is using"):
        supervisor.start(cfg=work.settings())
    with pytest.raises(supervisor.SupervisorError, match="work runs outside the service"):
        supervisor_fleet.refuse_unmanaged()


def test_status_all_counts_a_terminal_instance_as_running(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    work = _work()
    monkeypatch.setattr(instances, "data_dir_in_use", lambda d: d == work.data_dir)
    assert service_cli.main(["status", "--all", "--json"]) == 0
    rows = {r["name"]: r for r in json.loads(capsys.readouterr().out)}
    assert (rows["work"]["state"], rows["work"]["running"]) == ("running", True)
    assert rows["default"]["running"] is False


def test_the_tray_launched_from_a_named_instance_is_the_default_ones(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _work()
    instances.select(["--instance", "work"])
    seen: dict[str, object] = {}
    monkeypatch.setattr(autostart.subprocess, "Popen", lambda _cmd, **kw: seen.update(kw))
    autostart.launch(autostart.TRAY)
    env = seen["env"]
    assert isinstance(env, dict)
    assert "PRECURSOR_INSTANCE" not in env


def test_an_update_aborts_and_restores_when_an_instance_will_not_stop(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _work()
    calls: list[str] = []
    monkeypatch.setattr(supervisor, "status", lambda *_a: supervisor.Status(True, _state(1, 8000)))

    def _stop(**kw: object) -> bool:
        cfg = kw["cfg"]
        assert isinstance(cfg, config.Settings)
        if cfg.instance == "work":
            raise OSError("access denied")
        calls.append(f"stop {cfg.instance}")
        return True

    def _start(**kw: object) -> supervisor.Status:
        cfg = kw["cfg"]
        assert isinstance(cfg, config.Settings)
        calls.append(f"start {cfg.instance}")
        return supervisor.Status(True, None)

    monkeypatch.setattr(supervisor, "stop", _stop)
    monkeypatch.setattr(supervisor, "start", _start)
    with pytest.raises(supervisor.SupervisorError, match="could not stop work"):
        supervisor_fleet.while_stopped(lambda: calls.append("apply"))
    assert calls == ["stop default", "start default"]

    # A failed recovery is reported too.
    calls.clear()
    monkeypatch.setattr(
        supervisor, "start", lambda **_k: (_ for _ in ()).throw(OSError("port gone"))
    )
    with pytest.raises(supervisor.SupervisorError, match="could not start again default: port"):
        supervisor_fleet.while_stopped(lambda: calls.append("apply"))
    assert "apply" not in calls


def test_a_login_item_comes_back_with_its_own_configuration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, object] = {}
    monkeypatch.setattr(supervisor, "managed_unit", lambda *_a: autostart.APP)
    monkeypatch.setattr(
        supervisor, "start", lambda **kw: seen.update(kw) or supervisor.Status(True, None)
    )
    supervisor_fleet.start_as_before([(instances.default_instance(), _state(1, 8123))])
    assert "port" not in seen and "host" not in seen


def _relocated_default(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """An installed default moved by PRECURSOR_DATA_DIR, whose .env pins 8555."""
    monkeypatch.setattr(config, "is_source_checkout", lambda: False)
    monkeypatch.setattr(instances, "is_source_checkout", lambda: False)
    data = tmp_path / "elsewhere"
    data.mkdir()
    (data / ".env").write_text("PRECURSOR_PORT=8555\n", encoding="utf-8")
    monkeypatch.setenv("PRECURSOR_DATA_DIR", str(data))
    return data


def test_the_default_settings_follow_its_data_dir(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    data = _relocated_default(monkeypatch, tmp_path)
    default = instances.default_instance()
    cfg = default.settings()
    # Its `.env` is the one in its data directory, where the supervisor runs it.
    assert cfg.data_dir == default.data_dir == str(data.resolve())
    assert cfg.port == 8555


def test_the_login_item_yields_to_a_terminal_instance(monkeypatch: pytest.MonkeyPatch) -> None:
    """The app would refuse the claimed data dir; exiting non-zero would loop."""
    monkeypatch.setattr(instances, "data_dir_in_use", lambda _d: True)

    def _must_not_run(*_a: object, **_k: object) -> None:
        raise AssertionError("run_foreground started over a claimed data dir")

    monkeypatch.setattr("precursor.backend.__main__._run_prod", _must_not_run)
    cwd = os.getcwd()
    try:
        supervisor.run_foreground()
    finally:
        os.chdir(cwd)
    assert supervisor.status().running is False


def test_stopping_a_login_item_waits_for_the_claim_to_go(monkeypatch: pytest.MonkeyPatch) -> None:
    claims = iter([True, True, False])
    monkeypatch.setattr(instances, "data_dir_in_use", lambda _d: next(claims, False))
    running = iter([True])  # running when asked first, then gone
    monkeypatch.setattr(
        supervisor, "status", lambda *_a: supervisor.Status(next(running, False), None)
    )
    monkeypatch.setattr(supervisor, "managed_unit", lambda *_a: autostart.APP)
    monkeypatch.setattr(autostart, "stop_unit", lambda _unit: None)
    monkeypatch.setattr(supervisor.time, "sleep", lambda _s: None)
    assert supervisor.stop(timeout=5) is True
    assert next(claims, "drained") == "drained"


def test_stopping_a_yielded_login_item_ignores_the_terminal_runs_claim(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """It yielded to a terminal run (exit 0), whose claim a stop never releases."""
    monkeypatch.setattr(instances, "data_dir_in_use", lambda _d: True)
    monkeypatch.setattr(supervisor, "managed_unit", lambda *_a: autostart.APP)
    monkeypatch.setattr(autostart, "stop_unit", lambda _unit: None)
    assert supervisor.stop(timeout=0.5) is False


def test_a_login_item_that_will_not_stop_is_an_error(monkeypatch: pytest.MonkeyPatch) -> None:
    """Its record is gone but its claim isn't: nothing may act as if it stopped."""
    running = iter([True])
    monkeypatch.setattr(
        supervisor, "status", lambda *_a: supervisor.Status(next(running, False), None)
    )
    monkeypatch.setattr(instances, "data_dir_in_use", lambda _d: True)
    monkeypatch.setattr(supervisor, "managed_unit", lambda *_a: autostart.APP)
    monkeypatch.setattr(autostart, "stop_unit", lambda _unit: None)
    with pytest.raises(supervisor.SupervisorError, match="did not stop"):
        supervisor.stop(timeout=0)


def test_a_detached_run_is_stopped_even_with_a_login_item(monkeypatch: pytest.MonkeyPatch) -> None:
    """`service start --port` runs it outside the unit: booting the unit out can't stop it."""
    import subprocess
    import sys

    # Its own process group, as `service start` spawns it: on Windows the stop
    # sends Ctrl+Break to the pid's group, which would otherwise be the test
    # runner's console (and its shell).
    flags = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    child = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        creationflags=flags,
        start_new_session=os.name != "nt",
    )
    try:
        supervisor._write_state(_state(child.pid, 8000))
        monkeypatch.setattr(supervisor, "managed_unit", lambda *_a: autostart.APP)
        monkeypatch.setattr(autostart, "stop_unit", lambda _unit: None)
        assert supervisor.stop(timeout=0.5) is True
        assert child.wait(timeout=10) is not None
        assert supervisor.status().running is False
    finally:
        child.kill()
        child.wait()


def test_one_invalid_env_file_fails_alone_in_all(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    work = _work()
    with work.env_file.open("a", encoding="utf-8") as handle:
        handle.write("PRECURSOR_LOG_FILE_BACKUPS=three\n")
    with pytest.raises(instances.InstanceError, match="work: invalid settings"):
        work.settings()
    service_cli.main(["status", "--all"])
    out = capsys.readouterr().out
    assert "default: stopped" in out
    assert "work: invalid" in out
    # Not running (nothing holds its data dir): updates and restarts go on.
    assert supervisor_fleet.running() == []
    assert supervisor_fleet.while_stopped(lambda: "applied") == ("applied", [])
    monkeypatch.setattr(supervisor, "start", lambda **_k: supervisor.Status(True, None))
    outcomes = supervisor_fleet.start()
    assert [(o.instance.name, bool(o.error)) for o in outcomes] == [
        ("default", False),
        ("work", True),
    ]


def test_a_relocated_default_keeps_its_port(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _relocated_default(monkeypatch, tmp_path)
    assert instances.port_of(instances.default_instance()) == 8555
    _, port = instances.add("work")
    assert port == 8556  # never the default's own port


def test_a_child_for_another_instance_drops_the_callers_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    work = _work()
    instances.select(["--instance", "work"])
    monkeypatch.setenv("PRECURSOR_PORT", "9100")
    assert "PRECURSOR_PORT" not in supervisor.child_env(instances.default_instance().settings())
    assert supervisor.child_env(work.settings())["PRECURSOR_PORT"] == "9100"


def test_a_detached_restart_names_its_instance(monkeypatch: pytest.MonkeyPatch) -> None:
    spawned: list[list[str]] = []
    monkeypatch.setattr(supervisor, "restartable", lambda *_a: (True, "ready"))
    monkeypatch.setattr(
        supervisor.winproc, "spawn_detached", lambda argv, **_k: spawned.append(argv)
    )
    supervisor.request_detached_restart(instances.default_instance().settings())
    assert spawned[0][-4:] == ["--instance", "default", "service", "restart"]

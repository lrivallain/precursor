"""Precursor Manager (#590): the window's bridge, its login items, its process."""

from __future__ import annotations

import json
import os
import sys
import types
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from precursor.backend import __main__ as entry
from precursor.backend import autostart, config, file_lock, instances, supervisor, tray
from precursor.backend import tray_instances as ti
from precursor.backend.manager import api, login_item, window
from tests.support import fake_running, isolate_instances, runtime_state


@pytest.fixture(autouse=True)
def _registry(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("PRECURSOR_DATA_DIR", str(tmp_path / "default"))
    root = isolate_instances(monkeypatch, tmp_path)
    yield root
    config.get_settings.cache_clear()


def _record(monkeypatch: pytest.MonkeyPatch, *kinds: str) -> list[tuple[str, str]]:
    """Stub the supervisor's ``kinds``; record (kind, instance) per call."""
    seen: list[tuple[str, str]] = []

    def stub(kind: str) -> Callable[..., Any]:
        def call(*, cfg: config.Settings, **_: object) -> Any:
            seen.append((kind, cfg.instance))
            return False if kind == "stop" else supervisor.Status(False, None)

        return call

    for kind in kinds:
        monkeypatch.setattr(supervisor, kind, stub(kind))
    return seen


def _fake_login_items(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """install/uninstall write and delete the (throwaway) unit file, nothing else."""
    seen: list[tuple[str, str]] = []

    def install(unit: autostart.Unit) -> None:
        seen.append(("install", unit.instance))
        path = autostart._target_path(unit)
        assert path is not None
        path.write_text("", encoding="utf-8")

    def uninstall(unit: autostart.Unit) -> None:
        seen.append(("uninstall", unit.instance))
        path = autostart._target_path(unit)
        assert path is not None
        path.unlink(missing_ok=True)

    monkeypatch.setattr(autostart, "install", install)
    monkeypatch.setattr(autostart, "uninstall", uninstall)
    return seen


def _rows(snapshot: api.Snapshot) -> dict[str, api.InstanceRow]:
    return {row["name"]: row for row in snapshot["instances"]}


# --- snapshot -----------------------------------------------------------------


def test_snapshot_describes_every_instance(monkeypatch: pytest.MonkeyPatch) -> None:
    work, _ = instances.add("work", port=9100, color="violet")
    fake_running(monkeypatch, "work")

    snapshot = api.ManagerApi().snapshot()

    assert [row["name"] for row in snapshot["instances"]] == ["default", "work"]
    assert snapshot["named_colors"] == instances.NAMED_COLORS
    assert snapshot["suggested_port"] == 9101
    assert snapshot["version"]
    default, row = snapshot["instances"]
    assert row == {
        "name": "work",
        "is_default": False,
        "port": 9100,
        "color": "#8b5cf6",
        "state": "running",
        "error": None,
        "url": "http://127.0.0.1:9100/",
        "version": "2026.1.0",
        "data_dir": work.data_dir,
        "env_file": str(work.env_file),
        "log_file": str(Path(work.data_dir) / "logs" / "precursor.log"),
        "login_item": False,
        "deletable_data": True,
    }
    assert default["is_default"] and default["state"] == "stopped"
    assert default["url"] is None and default["version"] == ""
    assert default["deletable_data"] is False
    assert default["log_file"] and Path(default["log_file"]).name == "precursor.log"
    json.dumps(snapshot)  # what pywebview hands the page


def test_a_broken_env_reads_as_an_error_not_a_crash() -> None:
    work, _ = instances.add("work")
    work.env_file.write_bytes(b"PRECURSOR_PORT=9100\n\xff=x\n")
    row = _rows(api.ManagerApi().snapshot())["work"]
    assert row["state"] == "error"
    assert row["error"] and "UTF-8" in row["error"]


def test_a_login_item_shows(monkeypatch: pytest.MonkeyPatch) -> None:
    _fake_login_items(monkeypatch)
    instances.add("work")
    autostart.install(autostart.app_unit("work"))
    assert _rows(api.ManagerApi().snapshot())["work"]["login_item"] is True


# --- actions ------------------------------------------------------------------


def test_lifecycle_actions_use_the_instances_own_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    instances.add("work")
    seen = _record(monkeypatch, "start", "stop", "restart")
    manager = api.ManagerApi()
    manager.start("work")
    manager.stop("work")
    manager.restart("default")
    assert seen == [("start", "work"), ("stop", "work"), ("restart", "default")]
    with pytest.raises(instances.InstanceError, match="Unknown instance 'ghost'"):
        manager.start("ghost")


def test_start_all_and_stop_all_report_who_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    instances.add("work")
    instances.add("lab")
    seen = _record(monkeypatch, "start", "stop")
    manager = api.ManagerApi()
    manager.start_all()
    manager.stop_all()
    assert [kind for kind, _ in seen] == ["start"] * 3 + ["stop"] * 3

    def refuse(**_: object) -> None:
        raise supervisor.SupervisorError("port taken")

    monkeypatch.setattr(supervisor, "start", refuse)
    with pytest.raises(supervisor.SupervisorError, match="default: port taken; work: port"):
        manager.start_all()


def test_add_colour_and_remove_return_the_new_list() -> None:
    manager = api.ManagerApi()
    # A JavaScript number may come as a float; `.env` still gets an integer.
    rows = _rows(manager.add("work", 9100.0, "#ABC"))  # type: ignore[arg-type]
    assert rows["work"]["port"] == 9100 and rows["work"]["color"] == "#abc"
    assert "PRECURSOR_PORT=9100\n" in Path(rows["work"]["env_file"]).read_text(encoding="utf-8")
    assert _rows(manager.add("auto", None, ""))["auto"]["port"] == 9101

    assert _rows(manager.set_color("work", ""))["work"]["color"] == ""
    with pytest.raises(instances.InstanceError, match="keeps the Precursor logo"):
        manager.set_color("default", "red")

    data_dir = Path(rows["work"]["data_dir"])
    assert "work" not in _rows(manager.remove("work", True))
    assert not data_dir.exists()


def test_rename_and_remove_refuse_a_running_instance_before_its_login_item(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    work, _ = instances.add("work")
    seen = _fake_login_items(monkeypatch)
    autostart.install(autostart.app_unit("work"))
    Path(work.data_dir, "runtime.json").write_text(
        json.dumps({"pid": os.getpid(), "url": "http://127.0.0.1:8001/"}), encoding="utf-8"
    )
    manager = api.ManagerApi()
    for action in (lambda: manager.rename("work", "office"), lambda: manager.remove("work", False)):
        with pytest.raises(instances.InstanceError, match="running: stop it first"):
            action()
    # Dropping it would have stopped the instance.
    assert seen == [("install", "work")]


def test_rename_moves_the_login_item_to_the_new_name(monkeypatch: pytest.MonkeyPatch) -> None:
    instances.add("work")
    seen = _fake_login_items(monkeypatch)
    stops = _record(monkeypatch, "stop")
    autostart.install(autostart.app_unit("work"))

    rows = _rows(api.ManagerApi().rename("work", "office"))

    assert seen == [("install", "work"), ("uninstall", "work"), ("install", "office")]
    # Registering starts it (launchd, systemd): it was stopped, so it stays so.
    assert stops == [("stop", "office")]
    assert rows["office"]["login_item"] is True
    assert "work" not in rows


def test_a_failed_rename_puts_the_login_item_back(
    monkeypatch: pytest.MonkeyPatch, _registry: Path
) -> None:
    instances.add("work")
    seen = _fake_login_items(monkeypatch)
    stops = _record(monkeypatch, "stop")
    autostart.install(autostart.app_unit("work"))
    (_registry / "instances" / "office").mkdir()

    with pytest.raises(instances.InstanceError, match="already exists"):
        api.ManagerApi().rename("work", "office")

    assert seen[1:] == [("uninstall", "work"), ("install", "work")]
    assert stops == [("stop", "work")]
    assert login_item.installed("work")


def test_remove_drops_the_login_item(monkeypatch: pytest.MonkeyPatch) -> None:
    instances.add("work")
    seen = _fake_login_items(monkeypatch)
    autostart.install(autostart.app_unit("work"))
    assert "work" not in _rows(api.ManagerApi().remove("work", False))
    assert seen == [("install", "work"), ("uninstall", "work")]
    assert not login_item.installed("work")


def test_the_login_switch_leaves_a_stopped_instance_stopped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instances.add("work")
    seen = _fake_login_items(monkeypatch)
    calls = _record(monkeypatch, "reserve_port", "stop", "start")
    manager = api.ManagerApi()

    assert _rows(manager.set_login_item("work", True))["work"]["login_item"] is True
    assert seen == [("install", "work")]
    assert calls == [("reserve_port", "work"), ("stop", "work")]

    calls.clear()
    assert _rows(manager.set_login_item("work", False))["work"]["login_item"] is False
    assert calls == []


def test_the_login_switch_keeps_a_running_instance_running(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instances.add("work")
    _fake_login_items(monkeypatch)
    calls = _record(monkeypatch, "reserve_port", "stop", "start")
    monkeypatch.setattr(
        supervisor, "status", lambda cfg=None: supervisor.Status(True, runtime_state(8001))
    )
    monkeypatch.setattr(login_item, "_SETTLE_SECONDS", 0.0)
    manager = api.ManagerApi()

    manager.set_login_item("work", True)
    assert calls == [("reserve_port", "work")]
    calls.clear()
    # Dropping a launchd/systemd unit stops its process: started again.
    manager.set_login_item("work", False)
    assert calls == [("start", "work")]


def test_open_needs_a_running_instance(monkeypatch: pytest.MonkeyPatch) -> None:
    instances.add("work", port=9100)
    opened: list[str] = []
    monkeypatch.setattr(ti.webbrowser, "open", opened.append)
    manager = api.ManagerApi()
    with pytest.raises(supervisor.SupervisorError, match="not running"):
        manager.open("work")
    fake_running(monkeypatch, "work")
    manager.open("work")
    assert opened == ["http://127.0.0.1:9100/"]


def test_files_open_on_the_desktop(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    work, _ = instances.add("work")
    revealed: list[Path] = []
    edited: list[Path] = []
    monkeypatch.setattr(ti.desktop, "reveal", revealed.append)
    monkeypatch.setattr(ti.desktop, "edit_text", edited.append)
    manager = api.ManagerApi()

    manager.reveal("work")
    manager.open_log("work")  # no log yet: its folder
    assert revealed == [Path(work.data_dir).resolve(), Path(work.data_dir) / "logs"]

    manager.edit_env("work")
    # `default` has no `.env` yet (the root's parent, in a checkout): one is made.
    manager.edit_env("default")
    default_env = instances.env_file_of(instances.default_instance())
    assert edited == [work.env_file, default_env]
    assert default_env.read_text(encoding="utf-8").startswith("#")


def test_log_tail_reads_the_end_of_the_instances_log() -> None:
    work, _ = instances.add("work")
    log = Path(work.data_dir) / "logs" / "precursor.log"
    log.parent.mkdir(parents=True)
    log.write_text("".join(f"line {i}\n" for i in range(10)), encoding="utf-8")
    tail = api.ManagerApi().log_tail("work", 3)
    assert tail == {"path": str(log), "lines": ["line 7", "line 8", "line 9"]}
    assert api.ManagerApi().log_tail("default", 3)["lines"] == []


def test_log_tail_reads_only_the_end(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    log = tmp_path / "big.log"
    log.write_bytes(b"".join(b"%08d %s\n" % (i, b"x" * 90) for i in range(50_000)))
    read: list[int] = []
    real_open = Path.open

    def spy_open(self: Path, *args: Any, **kwargs: Any) -> Any:
        handle = real_open(self, *args, **kwargs)
        real_read = handle.read

        def counted(size: int = -1) -> bytes:
            data: bytes = real_read(size)
            read.append(len(data))
            return data

        handle.read = counted
        return handle

    monkeypatch.setattr(Path, "open", spy_open)
    lines = api.tail(log, 200)
    assert len(lines) == 200
    assert lines[0].startswith("00049800 ") and lines[-1].startswith("00049999 ")
    assert sum(read) < 100_000 < log.stat().st_size
    # Capped, and the first (partial) line of a mid-file read is dropped.
    assert len(api.tail(log, 10**9)) == 1000
    assert all(line.endswith("x" * 90) for line in api.tail(log, 1000))


# --- the window's process -----------------------------------------------------


def test_main_without_pywebview(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(window, "available", lambda: False)
    assert window.main([]) == 1
    assert "pywebview" in capsys.readouterr().err


def test_main_without_a_built_page(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    monkeypatch.setattr(window, "available", lambda: True)
    monkeypatch.setattr(window, "frontend_dist_dir", lambda: tmp_path)
    assert window.main([]) == 1
    assert "make build" in capsys.readouterr().err
    monkeypatch.setattr(window, "frontend_dist_dir", lambda: None)
    assert window.main([]) == 1


def _fake_webview(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> dict[str, Any]:
    (tmp_path / "manager.html").write_text("<html></html>", encoding="utf-8")
    monkeypatch.setattr(window, "available", lambda: True)
    monkeypatch.setattr(window, "frontend_dist_dir", lambda: tmp_path)
    calls: dict[str, Any] = {}
    module = types.ModuleType("webview")
    module.create_window = lambda *args, **kwargs: calls.update(window=(args, kwargs))  # type: ignore[attr-defined]
    module.start = lambda **kwargs: calls.update(start=kwargs)  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "webview", module)
    return calls


def test_main_opens_the_page_with_the_bridge(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls = _fake_webview(monkeypatch, tmp_path)
    assert window.main([]) == 0
    args, kwargs = calls["window"]
    assert args == ("Precursor Manager",)
    assert kwargs["url"] == str(tmp_path / "manager.html")
    assert isinstance(kwargs["js_api"], api.ManagerApi)
    assert calls["start"] == {"http_server": True, "debug": False}


def test_one_window_at_a_time(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    calls = _fake_webview(monkeypatch, tmp_path)
    with file_lock.held(instances.root() / "manager.lock"):
        assert window.main([]) == 0
    assert "already open" in capsys.readouterr().out
    assert "window" not in calls


def test_a_window_that_cant_start_says_why(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    _fake_webview(monkeypatch, tmp_path)

    def no_gui(**_: object) -> None:
        raise RuntimeError("no GTK or QT")

    monkeypatch.setattr(sys.modules["webview"], "start", no_gui)
    assert window.main([]) == 1
    assert "no GTK or QT" in capsys.readouterr().err


def test_precursor_manager_is_a_subcommand(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(window, "available", lambda: False)
    monkeypatch.setattr("sys.argv", ["precursor", "manager"])
    with pytest.raises(SystemExit) as exit_info:
        entry.main()
    assert exit_info.value.code == 1


# --- the tray -----------------------------------------------------------------


def _actions() -> tuple[ti.Actions, list[str]]:
    notes: list[str] = []
    return ti.Actions(lambda _l, fn: fn(), lambda t, m: notes.append(f"{t}: {m}")), notes


def test_the_tray_spawns_the_manager(monkeypatch: pytest.MonkeyPatch) -> None:
    launched: list[autostart.Unit] = []
    monkeypatch.setattr(autostart, "launch", launched.append)
    monkeypatch.setattr(window, "available", lambda: True)
    actions, notes = _actions()
    actions.open_manager()
    assert [u.args for u in launched] == [("manager",)]
    assert notes == []


def test_the_tray_says_how_to_install_the_manager(monkeypatch: pytest.MonkeyPatch) -> None:
    launched: list[autostart.Unit] = []
    monkeypatch.setattr(autostart, "launch", launched.append)
    monkeypatch.setattr(window, "available", lambda: False)
    actions, notes = _actions()
    actions.open_manager()
    assert launched == []
    assert notes and "uv tool install" in notes[0]


@pytest.mark.skipif(not tray.gui_available(), reason="needs the `tray` extra (pystray + Pillow)")
@pytest.mark.parametrize("several", [False, True])
def test_the_tray_menu_offers_the_manager(monkeypatch: pytest.MonkeyPatch, several: bool) -> None:
    if several:
        instances.add("work")
    fake_running(monkeypatch)
    labels = [str(item.text) for item in tray.TrayApp(check_updates=False)._build_menu()]
    assert "Manage instances…" in labels[:5]

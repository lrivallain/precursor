"""One tray for every instance (#569): rows, actions and the menu."""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from pathlib import Path

import pytest

from precursor.backend import config, instances, supervisor, supervisor_fleet, tray
from precursor.backend import tray_instances as ti
from tests.support import isolate_instances, runtime_state

requires_gui = pytest.mark.skipif(
    not tray.gui_available(), reason="needs the `tray` extra (pystray + Pillow)"
)


@pytest.fixture(autouse=True)
def _registry(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """A throwaway registry; `default` keeps its data under tmp_path too."""
    monkeypatch.setenv("PRECURSOR_DATA_DIR", str(tmp_path / "default"))
    isolate_instances(monkeypatch, tmp_path)
    yield
    config.get_settings.cache_clear()


def _running(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    def status_of(instance: instances.Instance) -> supervisor.Status:
        if instance.name in names:
            return supervisor.Status(True, runtime_state(instances.port_of(instance)))
        return supervisor.Status(False, None)

    monkeypatch.setattr(supervisor_fleet, "status_of", status_of)


def _inline() -> tuple[ti.Actions, list[str]]:
    """Actions that run at once and record what they were asked."""
    errors: list[str] = []

    def background(label: str, fn: Callable[[], object]) -> None:
        try:
            fn()
        except supervisor.SupervisorError as exc:
            errors.append(f"{label}: {exc}")

    return ti.Actions(background, lambda title, msg: errors.append(f"{title}: {msg}")), errors


def test_rows_follow_the_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    _running(monkeypatch, "work")
    assert [r.instance.name for r in ti.poll()] == ["default"]

    instances.add("work", port=9100)
    rows = ti.poll()
    assert [(r.instance.name, r.running) for r in rows] == [("default", False), ("work", True)]
    assert rows[1].label == "🟢 work — :9100"
    assert rows[0].label == "⚪ default — stopped"
    assert ti.summary(rows) == "Precursor — 1 of 2 running"
    assert ti.summary(rows[:1]) == "Precursor — stopped"


def test_an_unreadable_instance_is_a_row_not_a_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    instances.add("work")

    def status_of(instance: instances.Instance) -> supervisor.Status:
        if instance.name == "work":
            raise supervisor.SupervisorError("work: invalid settings (port)")
        return supervisor.Status(False, None)

    monkeypatch.setattr(supervisor_fleet, "status_of", status_of)
    work = ti.poll()[1]
    assert work.error == "work: invalid settings (port)"
    assert work.label == "🔴 work — running, settings unreadable"


def test_an_undecodable_env_file_fails_alone() -> None:
    work, _ = instances.add("work")
    work.env_file.write_bytes(b"PRECURSOR_PORT=9100\n\xff=x\n")
    rows = ti.poll()
    assert [r.instance.name for r in rows] == ["default", "work"]
    # Stopped, so it can't have started with those settings: it reads as such,
    # and starting it reports the file.
    assert not rows[1].running


def test_actions_use_the_instances_own_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    work, _ = instances.add("work", port=9100)
    seen: list[tuple[str, str, int]] = []

    def record(kind: str) -> Callable[..., supervisor.Status]:
        def call(*, cfg: config.Settings, **_: object) -> supervisor.Status:
            seen.append((kind, cfg.instance, cfg.port))
            return supervisor.Status(False, None)

        return call

    for kind in ("start", "stop", "restart"):
        monkeypatch.setattr(supervisor, kind, record(kind))
    actions, errors = _inline()
    actions.start(work)
    actions.stop(work)
    actions.restart(work)
    assert seen == [("start", "work", 9100), ("stop", "work", 9100), ("restart", "work", 9100)]
    assert errors == []


def test_start_all_reports_who_failed(monkeypatch: pytest.MonkeyPatch) -> None:
    instances.add("work")

    def start(*, cfg: config.Settings, **_: object) -> supervisor.Status:
        if cfg.instance == "work":
            raise supervisor.SupervisorError("port taken")
        return supervisor.Status(True, None)

    monkeypatch.setattr(supervisor, "start", start)
    actions, errors = _inline()
    actions.start_all()
    assert errors == ["starting all: work: port taken"]


def test_the_log_of_a_stopped_instance_is_its_own(monkeypatch: pytest.MonkeyPatch) -> None:
    work, _ = instances.add("work")
    opened: list[Path] = []
    monkeypatch.setattr(ti.desktop, "open_file", opened.append)
    actions, _ = _inline()
    actions.open_log(ti.Row(work, supervisor.Status(False, None)))
    assert opened and opened[0].is_relative_to(Path(work.data_dir))


def test_the_icon_runs_when_any_instance_does(monkeypatch: pytest.MonkeyPatch) -> None:
    instances.add("work")
    _running(monkeypatch, "work")
    monkeypatch.setattr(tray.supervisor, "status", lambda: supervisor.Status(False, None))
    app = tray.TrayApp(check_updates=False)
    assert app._icon_state() == "running"
    assert app._title() == "Precursor — 1 of 2 running"


def _labels(menu: object) -> list[str]:
    return [str(item.text) for item in menu]  # type: ignore[attr-defined]


@requires_gui
def test_one_instance_keeps_the_flat_menu() -> None:
    labels = _labels(tray.TrayApp(check_updates=False)._build_menu())
    assert "Open Precursor" in labels
    assert "Start all" not in labels


@requires_gui
def test_several_instances_get_a_submenu_each(monkeypatch: pytest.MonkeyPatch) -> None:
    _running(monkeypatch, "work")
    app = tray.TrayApp(check_updates=False)
    menu = app._build_menu()
    assert "Start all" not in _labels(menu)

    # Added from the CLI while the tray runs: there on the next poll.
    instances.add("work", port=9100)
    app._refresh()
    labels = _labels(menu)
    assert "🟢 work — :9100" in labels
    assert "⚪ default — stopped" in labels
    assert {"Start all", "Stop all"} <= set(labels)
    assert "Open Precursor" not in labels

    # A click on the icon opens the running one.
    assert next(i for i in menu._items[0]() if i.default).visible is False

    work = next(i for i in menu if str(i.text) == "🟢 work — :9100")
    assert {"Open", "Stop", "Restart"} <= set(_labels(work.submenu))
    default = next(i for i in menu if str(i.text) == "⚪ default — stopped")
    assert "Start" in _labels(default.submenu)


def test_an_undecodable_env_never_stops_the_others(monkeypatch: pytest.MonkeyPatch) -> None:
    broken, _ = instances.add("broken")
    instances.add("work")
    broken.env_file.write_bytes(b"\xff=x\n")
    started: list[str] = []

    def start(*, cfg: config.Settings, **_: object) -> supervisor.Status:
        started.append(cfg.instance)
        return supervisor.Status(True, None)

    monkeypatch.setattr(supervisor, "start", start)
    actions, errors = _inline()
    actions.start_all()
    assert started == ["default", "work"]
    assert errors and "broken" in errors[0] and "UTF-8" in errors[0]


def test_a_named_instance_on_a_newer_build_marks_the_icon_stale(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    instances.add("work")
    _running(monkeypatch, "work")
    monkeypatch.setattr(tray.supervisor, "status", lambda: supervisor.Status(False, None))
    monkeypatch.setattr(tray, "_OWN_VERSION", "2025.1.0")
    assert tray.TrayApp(check_updates=False)._stale_build() == "2026.1.0"


def test_the_icons_own_instance_decides_staleness(monkeypatch: pytest.MonkeyPatch) -> None:
    # `work` left on an older build after a manual upgrade; default is current.
    instances.add("work")
    current = supervisor.Status(True, runtime_state(8000))
    monkeypatch.setattr(tray.supervisor, "status", lambda: current)
    monkeypatch.setattr(tray, "_OWN_VERSION", "2026.1.0")
    work_old = dataclasses.replace(runtime_state(8001), version="2025.9.0")
    monkeypatch.setattr(
        supervisor_fleet,
        "status_of",
        lambda i: supervisor.Status(True, work_old if i.name == "work" else runtime_state(8000)),
    )
    assert tray.TrayApp(check_updates=False)._stale_build() is None

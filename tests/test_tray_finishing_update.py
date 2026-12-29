"""The tray started by the Windows update helper, before the app is back (#713).

The helper holds the update lock through the install and the restarts, and the
app takes a while to answer after an install: until it does, the icon says an
update is finishing rather than "stopped", and keeps the result for later.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from precursor.backend import file_lock, supervisor, supervisor_fleet, tray
from precursor.backend.services import updates


@pytest.fixture
def lock(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "update.lock"
    monkeypatch.setattr(supervisor_fleet, "update_lock_path", lambda: path)
    return path


@pytest.fixture
def app(monkeypatch: pytest.MonkeyPatch, lock: Path) -> tray.TrayApp:
    stopped = supervisor.Status(running=False, state=None)
    monkeypatch.setattr(tray.supervisor, "status", lambda *_a, **_k: stopped)
    monkeypatch.setattr(tray.tray_instances, "poll", lambda: [])
    return tray.TrayApp(check_updates=False)


def test_no_lock_file_means_no_update(lock: Path) -> None:
    assert supervisor_fleet.update_running() is False
    assert not lock.exists()  # a probe never creates it


def test_a_held_lock_is_an_update_and_a_free_one_is_given_back(lock: Path) -> None:
    lock.touch()
    assert supervisor_fleet.update_running() is False
    with file_lock.held(lock, blocking=False) as taken:
        assert taken  # the probe let go of it
        assert supervisor_fleet.update_running() is True


def test_the_icon_is_busy_while_an_update_finishes(app: tray.TrayApp, lock: Path) -> None:
    with file_lock.held(lock):
        app._refresh()
        assert app._icon_state() == "busy"
        assert app._title() == "Precursor — finishing an update"
        assert "Finishing the update" in app._update_status()
    app._refresh()
    assert app._icon_state() == "stopped"


def test_the_result_waits_for_the_restarts(
    app: tray.TrayApp, lock: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Reported on the first poll after the helper lets go, not the first poll."""
    result = json.dumps({"ok": True, "message": "Updated to 2026.12.30."})
    monkeypatch.setattr(updates, "take_windows_update_result", lambda: json.loads(result))
    notes: list[tuple[str, str]] = []
    monkeypatch.setattr(app, "_notify", lambda title, message: notes.append((title, message)))

    with file_lock.held(lock):
        app._refresh()
        app._report_finished_update()
        assert notes == []
    app._refresh()
    app._report_finished_update()
    app._report_finished_update()
    assert notes == [("Precursor updated", "Updated to 2026.12.30.")]


def test_the_icons_own_update_is_not_mistaken_for_another(app: tray.TrayApp, lock: Path) -> None:
    """The tray holds the lock while it updates itself, and says "Installing…"."""
    app._busy = tray._UPDATING
    with file_lock.held(lock):
        app._refresh()
        assert app._finishing_update is False
        assert "Installing" in app._update_status()


def test_an_icon_started_mid_update_is_busy_from_its_first_draw(
    lock: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tray.tray_instances, "poll", lambda: [])
    with file_lock.held(lock):
        assert tray.TrayApp(check_updates=False)._icon_state() == "busy"


def test_a_check_at_startup_does_not_hide_the_helpers_update(
    app: tray.TrayApp, lock: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The automatic check runs busy too; the result still waits for the lock."""
    monkeypatch.setattr(
        updates, "take_windows_update_result", lambda: {"ok": True, "message": "Updated."}
    )
    notes: list[tuple[str, str]] = []
    monkeypatch.setattr(app, "_notify", lambda title, message: notes.append((title, message)))
    app._busy = "checking for updates"
    with file_lock.held(lock):
        app._refresh()
        app._report_finished_update()
        assert app._finishing_update is True
        assert notes == []

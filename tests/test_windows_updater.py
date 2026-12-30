"""The helper that finishes a Windows update from outside the tool environment.

It is plain stdlib Python so it can run while the package is being replaced, and
nothing about its sequencing is Windows-specific — so it is exercised here on
every platform with stand-in commands.
"""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import pytest

from precursor.backend import windows_updater

# Every test records notifications instead (`notifications`); these few check the real one.
_real_notify = windows_updater._notify


def _py(code: str) -> list[str]:
    return [sys.executable, "-c", code]


def _write(path: Path, text: str = "ran") -> list[str]:
    """A command that writes ``text`` to ``path``, all at once.

    Written aside, then moved into place: a test waiting for the file to exist
    (a process spawned, not waited on) must not read it half written, as an
    empty file.
    """
    part = f"{path}.part"
    return _py(
        f"import os; open({part!r}, 'w').write({text!r}); os.replace({part!r}, {str(path)!r})"
    )


@pytest.fixture(autouse=True)
def _fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(windows_updater, "_RETRY_DELAY_SECONDS", 0.0)


@pytest.fixture(autouse=True)
def notifications(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """The toasts the helper posts, recorded instead of shown."""
    shown: list[tuple[str, str]] = []
    monkeypatch.setattr(
        windows_updater, "_notify", lambda title, message, _log: shown.append((title, message))
    )
    return shown


def _job(tmp_path: Path, **overrides: Any) -> dict[str, Any]:
    job: dict[str, Any] = {
        "wait_pids": [],
        "commands": [_py("print('installed')")],
        "summaries": ["Installed 2026.9.2."],
        "app_command": None,
        "tray_command": None,
        "cwd": str(tmp_path),
        "log": str(tmp_path / "update.log"),
        "result": str(tmp_path / "result.json"),
        "from_version": "2026.9.1",
        "to_version": "2026.9.2",
    }
    job.update(overrides)
    return job


def test_a_successful_install_restarts_the_app_and_the_tray(tmp_path: Path) -> None:
    app, icon = tmp_path / "app", tmp_path / "tray"
    job = _job(tmp_path, app_command=_write(app), tray_command=_write(icon))

    result = windows_updater.run(job, io.StringIO())

    assert result["ok"] is True
    assert result["message"] == "Installed 2026.9.2."
    assert json.loads((tmp_path / "result.json").read_text(encoding="utf-8"))["ok"] is True
    assert app.read_text() == "ran"  # waited on
    deadline = time.monotonic() + 30  # spawned, not waited on
    while not icon.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert icon.read_text() == "ran"


def test_the_update_lock_is_held_through_the_install_and_released_after(tmp_path: Path) -> None:
    from precursor.backend import file_lock

    lock, probe = tmp_path / "update.lock", tmp_path / "probe"
    code = f"""
import os
f = open({str(lock)!r}, "a+b")
try:
    if os.name == "nt":
        import msvcrt
        f.seek(0)
        msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
    else:
        import fcntl
        fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    state = "free"
except OSError:
    state = "held"
open({str(probe)!r}, "w").write(state)
"""
    job = _job(tmp_path, lock=str(lock), commands=[_py(code)])
    assert windows_updater.run(job, io.StringIO())["ok"] is True
    assert probe.read_text() == "held"
    with file_lock.held(lock, blocking=False) as free:
        assert free


def test_the_helper_never_installs_without_the_update_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from precursor.backend import file_lock

    lock, installed = tmp_path / "update.lock", tmp_path / "installed"
    job = _job(tmp_path, lock=str(lock), commands=[_write(installed)])
    log = io.StringIO()
    with file_lock.held(lock):
        helper = threading.Thread(target=windows_updater.run, args=(job, log))
        monkeypatch.setattr(windows_updater, "_WAIT_SECONDS", 0.1)
        helper.start()
        helper.join(timeout=1)
        assert helper.is_alive() and not installed.exists()  # still waiting
    helper.join(timeout=30)
    assert installed.read_text() == "ran"
    assert "waiting for it to finish" in log.getvalue()


def test_every_instance_that_was_running_is_started_again(tmp_path: Path) -> None:
    default, work = tmp_path / "default", tmp_path / "work"
    job = _job(tmp_path, app_commands=[_write(default), _write(work)])

    assert windows_updater.run(job, io.StringIO())["ok"] is True
    assert default.read_text() == work.read_text() == "ran"


def test_the_tray_restarts_in_its_own_directory(tmp_path: Path) -> None:
    tray_dir = tmp_path / "default"
    tray_dir.mkdir()
    job = _job(tmp_path, tray_command=_py("import os; open('cwd', 'w').write(os.getcwd())"))
    job["tray_cwd"] = str(tray_dir)
    windows_updater.run(job, io.StringIO())
    deadline = time.monotonic() + 30  # spawned, not waited on
    while not (tray_dir / "cwd").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    assert (tray_dir / "cwd").exists()


def test_the_fallback_install_is_reported_as_such(tmp_path: Path) -> None:
    job = _job(
        tmp_path,
        commands=[_py("import sys; sys.exit(3)"), _py("pass")],
        summaries=["Installed.", "Installed. Skipped kanban."],
    )
    result = windows_updater.run(job, io.StringIO())
    assert result["ok"] is True
    assert result["message"] == "Installed. Skipped kanban."


def test_a_failed_install_still_brings_the_app_back(tmp_path: Path) -> None:
    """A stopped app nobody restarts is worse than the previous build."""
    app = tmp_path / "app"
    failing = _py("import sys; sys.stderr.write('No solution found\\n'); sys.exit(1)")
    job = _job(tmp_path, commands=[failing], app_command=_write(app))

    log = io.StringIO()
    result = windows_updater.run(job, log)

    assert result["ok"] is False
    assert "No solution found" in result["message"]
    assert app.read_text() == "ran"
    assert "Update failed" in log.getvalue()


def test_files_still_in_use_are_retried(tmp_path: Path) -> None:
    """The launchers around the caller exit a beat after it does."""
    counter = tmp_path / "attempts"
    flaky = _py(
        "import sys; from pathlib import Path\n"
        f"p = Path({str(counter)!r}); n = int(p.read_text()) if p.exists() else 0\n"
        "p.write_text(str(n + 1))\n"
        "if n < 2:\n"
        "    sys.stderr.write('failed to remove file: Access is denied. (os error 5)\\n')\n"
        "    sys.exit(2)\n"
    )
    result = windows_updater.run(_job(tmp_path, commands=[flaky]), io.StringIO())
    assert result["ok"] is True
    assert counter.read_text() == "3"


def test_an_ordinary_failure_is_not_retried(tmp_path: Path) -> None:
    counter = tmp_path / "attempts"
    failing = _py(
        "import sys; from pathlib import Path\n"
        f"p = Path({str(counter)!r}); p.write_text(p.read_text() + 'x' if p.exists() else 'x')\n"
        "sys.exit(1)\n"
    )
    windows_updater.run(_job(tmp_path, commands=[failing]), io.StringIO())
    assert counter.read_text() == "x"


def test_it_waits_for_the_caller_to_exit(tmp_path: Path) -> None:
    caller = subprocess.Popen(_py("import time; time.sleep(1.5)"))
    # Reaped as it exits: an unreaped child lingers as a zombie, which still
    # answers a liveness probe. The real caller is never our child.
    reaper = threading.Thread(target=caller.wait)
    reaper.start()
    started = time.monotonic()
    windows_updater.run(_job(tmp_path, wait_pids=[caller.pid]), io.StringIO())
    reaper.join()
    assert 1.0 <= time.monotonic() - started < 60


def test_a_caller_that_never_exits_is_not_killed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(windows_updater, "_WAIT_SECONDS", 0.2)
    log = io.StringIO()
    windows_updater._wait_for_exit([os.getpid()], windows_updater._Log(log), timeout=0.2)
    assert "still running" in log.getvalue()


def test_main_logs_to_the_job_file(tmp_path: Path) -> None:
    job_file = tmp_path / "job.json"
    job_file.write_text(json.dumps(_job(tmp_path)), encoding="utf-8")
    assert windows_updater.main([str(job_file)]) == 0
    text = (tmp_path / "update.log").read_text(encoding="utf-8")
    assert "Updating Precursor 2026.9.1 → 2026.9.2" in text
    assert "Update installed." in text


def test_the_helper_imports_nothing_from_precursor() -> None:
    """It runs while the package is deleted and rewritten underneath it."""
    source = Path(windows_updater.__file__).read_text(encoding="utf-8")
    assert "import precursor" not in source
    assert "from precursor" not in source


def test_the_tray_is_started_before_the_app(tmp_path: Path) -> None:
    """The app can take a minute to answer after an install: the icon comes
    back first, so there is something on screen meanwhile (#713)."""
    job = _job(tmp_path, app_commands=[_py("pass")], tray_command=_py("pass"))
    log = io.StringIO()
    windows_updater.run(job, log)
    text = log.getvalue()
    assert text.index("Starting the tray") < text.index("Starting Precursor")


def test_the_update_is_announced_once_on_success(
    tmp_path: Path, notifications: list[tuple[str, str]]
) -> None:
    job = _job(tmp_path, app_commands=[_py("pass")])
    assert windows_updater.run(job, io.StringIO())["ok"] is True
    assert len(notifications) == 1  # the restarted tray reports a success
    title, message = notifications[0]
    assert title == "Updating Precursor"
    assert "2026.9.2" in message and "starts again" in message


def test_an_update_with_no_instance_to_restart_says_so(
    tmp_path: Path, notifications: list[tuple[str, str]]
) -> None:
    windows_updater.run(_job(tmp_path, tray_command=_py("pass")), io.StringIO())
    assert notifications == [("Updating Precursor", "Installing 2026.9.2 in the background.")]


def test_a_failed_install_is_notified(tmp_path: Path, notifications: list[tuple[str, str]]) -> None:
    job = _job(tmp_path, commands=[_py("import sys; sys.exit(1)")], app_commands=[_py("pass")])
    assert windows_updater.run(job, io.StringIO())["ok"] is False
    assert [title for title, _ in notifications] == [
        "Updating Precursor",
        "Precursor update failed",
    ]
    assert str(tmp_path / "update.log") in notifications[1][1]


def test_notifications_are_windows_only(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    spawned: list[Any] = []
    monkeypatch.setattr(windows_updater.os, "name", "posix")
    monkeypatch.setattr(windows_updater.subprocess, "Popen", lambda *a, **k: spawned.append(a))
    _real_notify("t", "m", windows_updater._Log(io.StringIO()))
    assert spawned == []


def test_a_notification_passes_its_text_out_of_band(monkeypatch: pytest.MonkeyPatch) -> None:
    """Through the environment: no quoting of the title or message into a script."""
    spawned: list[tuple[Any, ...]] = []
    monkeypatch.setattr(windows_updater.os, "name", "nt")
    monkeypatch.setattr(windows_updater, "_no_window", lambda: {})
    monkeypatch.setattr(
        windows_updater.subprocess, "Popen", lambda argv, **kw: spawned.append((argv, kw))
    )
    _real_notify("Title 'x'", 'Body "y"', windows_updater._Log(io.StringIO()))

    ((argv, kwargs),) = spawned
    assert argv[0].lower().endswith("powershell.exe")
    assert argv[argv.index("-Command") + 1] == windows_updater._TOAST_SCRIPT
    assert kwargs["env"]["PRECURSOR_TOAST_TITLE"] == "Title 'x'"
    assert kwargs["env"]["PRECURSOR_TOAST_TEXT"] == 'Body "y"'


def test_a_notification_that_cannot_start_is_only_logged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(windows_updater.os, "name", "nt")
    monkeypatch.setattr(windows_updater, "_no_window", lambda: {})

    def refuse(*_a: Any, **_k: Any) -> None:
        raise OSError("no powershell")

    monkeypatch.setattr(windows_updater.subprocess, "Popen", refuse)
    log = io.StringIO()
    _real_notify("t", "m", windows_updater._Log(log))
    assert "Could not show a notification: no powershell" in log.getvalue()

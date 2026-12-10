"""The tray's "Manage instances…" (#590): the manager's own process, watched briefly."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import IO, Any

import pytest

from precursor.backend import config, instances, winproc
from precursor.backend import tray_instances as ti
from precursor.backend.manager import launch, window
from tests.support import isolate_instances


@pytest.fixture(autouse=True)
def _registry(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("PRECURSOR_DATA_DIR", str(tmp_path / "default"))
    root = isolate_instances(monkeypatch, tmp_path)
    monkeypatch.setattr(window, "available", lambda: True)
    monkeypatch.setattr(window, "page", lambda: tmp_path / "manager.html")
    # The watch runs inline: what it reports is seen before the test goes on.
    monkeypatch.setattr(launch, "_in_background", lambda target: target())
    yield root
    config.get_settings.cache_clear()


class _Child:
    """A spawned manager that exits with ``code`` at once, or stays open (``None``)."""

    def __init__(self, code: int | None) -> None:
        self.code = code

    def wait(self, timeout: float | None = None) -> int:
        if self.code is None and timeout is not None:
            raise subprocess.TimeoutExpired("manager", timeout)
        return self.code or 0


def _spawns(
    monkeypatch: pytest.MonkeyPatch, code: int | None = None, stderr: bytes = b""
) -> list[tuple[list[str], dict[str, Any]]]:
    seen: list[tuple[list[str], dict[str, Any]]] = []

    def popen(argv: list[str], **kwargs: Any) -> _Child:
        seen.append((argv, kwargs))
        handle: IO[bytes] = kwargs["stderr"]
        handle.write(stderr)
        return _Child(code)

    monkeypatch.setattr(launch.subprocess, "Popen", popen)
    return seen


def _open() -> list[str]:
    notes: list[str] = []
    ti.Actions(lambda _l, fn: fn(), lambda t, m: notes.append(f"{t}: {m}")).open_manager()
    return notes


def test_the_manager_runs_on_this_interpreter(monkeypatch: pytest.MonkeyPatch) -> None:
    """Not a `precursor` found on PATH, which may be another install."""
    monkeypatch.setattr("shutil.which", lambda _name: "/elsewhere/bin/precursor")
    monkeypatch.setattr(launch.sys, "platform", "darwin")
    spawns = _spawns(monkeypatch)

    assert _open() == []

    [(argv, kwargs)] = spawns
    assert argv == [sys.executable, "-m", "precursor.backend", "manager"]
    # Detached the way the supervisor detaches (follows the real OS, not the faked platform).
    assert all(kwargs[key] == value for key, value in winproc.detached().items())
    assert kwargs["stderr"].name == str(launch.error_log())
    # Away from the tray's working directory (`-m` would import a checkout there).
    assert kwargs["cwd"] == str(launch.error_log().parent)


def test_on_windows_the_manager_runs_windowless(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(launch.sys, "platform", "win32")
    argv = launch.command()
    assert Path(argv[0]).parent == Path(sys.executable).parent
    assert argv[1:] == ["-P", "-m", "precursor.backend", "manager"]


@pytest.mark.parametrize(
    ("missing", "title", "hint"),
    [("deps", "not installed", "uv tool install"), ("page", "not built", "make build")],
)
def test_a_manager_that_cant_open_is_never_spawned(
    monkeypatch: pytest.MonkeyPatch, missing: str, title: str, hint: str
) -> None:
    if missing == "deps":
        monkeypatch.setattr(window, "available", lambda: False)
    else:
        monkeypatch.setattr(window, "page", lambda: None)
    spawns = _spawns(monkeypatch)

    [note] = _open()

    assert spawns == []
    assert title in note and hint in note


def test_a_manager_that_dies_at_once_says_why(monkeypatch: pytest.MonkeyPatch) -> None:
    _spawns(monkeypatch, code=1, stderr=b"Traceback...\nRuntimeError: no WebView2\n\n")
    assert _open() == ["Could not open Precursor Manager: RuntimeError: no WebView2"]
    assert launch.error_log().read_text(encoding="utf-8").startswith("Traceback")


def test_each_launch_starts_a_fresh_error_log(monkeypatch: pytest.MonkeyPatch) -> None:
    _spawns(monkeypatch, code=1, stderr=b"old failure\n")
    _open()
    _spawns(monkeypatch, code=0)
    # Closed at once, but cleanly ("already open", say): nothing to report.
    assert _open() == []
    assert launch.error_log().read_bytes() == b""


def test_a_silent_failure_gives_its_exit_code(monkeypatch: pytest.MonkeyPatch) -> None:
    _spawns(monkeypatch, code=3)
    assert _open() == ["Could not open Precursor Manager: it exited with code 3"]


def test_a_spawn_that_fails_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(argv: list[str], **_: Any) -> None:
        raise FileNotFoundError(2, "No such file", argv[0])

    monkeypatch.setattr(launch.subprocess, "Popen", refuse)
    [note] = _open()
    assert note.startswith("Could not open Precursor Manager: ") and "No such file" in note


def test_the_error_log_is_beside_the_trays_log() -> None:
    assert launch.error_log() == Path(instances.default_instance().data_dir) / "logs" / (
        "manager.err.log"
    )

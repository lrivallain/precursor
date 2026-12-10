"""Handing the data directory to the desktop file manager.

The reveal path is thin, but it is the one place a user reaches the database and
the logs *when the app won't start* — so it must not depend on a running
instance, and it must say something useful when the platform has no file
manager to hand off to.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from precursor.backend import desktop


def _record(monkeypatch: pytest.MonkeyPatch, *, returncode: int = 0) -> list[list[str]]:
    seen: list[list[str]] = []

    def fake_run(cmd: list[str], **_kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.append(cmd)
        return subprocess.CompletedProcess(cmd, returncode, stdout="", stderr="boom")

    monkeypatch.setattr(desktop.subprocess, "run", fake_run)
    return seen


def test_reveal_invokes_the_platform_opener(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(desktop, "_opener", lambda: ["open"])
    seen = _record(monkeypatch)
    desktop.reveal(tmp_path)
    assert seen == [["open", str(tmp_path)]]


def test_reveal_creates_a_missing_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A fresh install hasn't written the data dir yet, and an empty folder is a
    better answer than a file manager error."""
    monkeypatch.setattr(desktop, "_opener", lambda: ["open"])
    _record(monkeypatch)
    target = tmp_path / "not" / "there" / "yet"
    desktop.reveal(target)
    assert target.is_dir()


def test_a_failing_opener_is_reported(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(desktop, "_opener", lambda: ["xdg-open"])
    monkeypatch.setattr(desktop.os, "name", "posix")
    _record(monkeypatch, returncode=3)
    with pytest.raises(desktop.RevealError, match="boom"):
        desktop.reveal(tmp_path)


def test_explorer_exit_code_is_ignored(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Explorer returns 1 even when it opened the window, so its code says
    nothing and treating it as failure would break the common case."""
    monkeypatch.setattr(desktop, "_opener", lambda: ["explorer"])
    monkeypatch.setattr(desktop.os, "name", "nt")
    _record(monkeypatch, returncode=1)
    desktop.reveal(tmp_path)  # must not raise


def test_no_file_manager_says_so_and_names_the_path(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(desktop, "_opener", lambda: None)
    with pytest.raises(desktop.RevealError, match=re.escape(str(tmp_path))):
        desktop.reveal(tmp_path)


def test_a_missing_opener_binary_is_not_fatal(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(desktop, "_opener", lambda: ["open"])

    def boom(*_args: Any, **_kwargs: Any) -> None:
        raise FileNotFoundError("open")

    monkeypatch.setattr(desktop.subprocess, "run", boom)
    with pytest.raises(desktop.RevealError):
        desktop.reveal(tmp_path)


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS opener")
def test_macos_uses_open() -> None:
    assert desktop._opener() == ["open"]


def test_linux_without_xdg_open_is_unsupported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(desktop.sys, "platform", "linux")
    monkeypatch.setattr(desktop.os, "name", "posix")
    monkeypatch.setattr(desktop.shutil, "which", lambda _name: None)
    assert desktop._opener() is None


def test_service_cli_exposes_the_same_action() -> None:
    """The tray must never be the only way to reach something."""
    from precursor.backend.service_cli import build_parser

    args = build_parser().parse_args(["data-dir", "--reveal"])
    assert args.reveal is True
    assert build_parser().parse_args(["data-dir"]).reveal is False


# --- opening a file rather than a folder --------------------------------------
#
# The tray's "Open log file" entry: same hand-off, minus the "create it" step,
# because conjuring an empty log would look like the app records nothing.


def test_open_file_hands_the_path_to_the_platform_opener(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(desktop, "_opener", lambda: ["open"])
    seen = _record(monkeypatch)
    log = tmp_path / "precursor.log"
    log.write_text("hello", encoding="utf-8")
    desktop.open_file(log)
    assert seen == [["open", str(log)]]


def test_open_file_refuses_to_invent_a_missing_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(desktop, "_opener", lambda: ["open"])
    _record(monkeypatch)
    missing = tmp_path / "nope.log"
    with pytest.raises(desktop.RevealError, match=re.escape(str(missing))):
        desktop.open_file(missing)
    assert not missing.exists()


def test_open_file_will_not_open_a_directory(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """`reveal` is the entry point for those, and it creates them."""
    monkeypatch.setattr(desktop, "_opener", lambda: ["open"])
    _record(monkeypatch)
    with pytest.raises(desktop.RevealError):
        desktop.open_file(tmp_path)


# --- edit_text: a text file in a text editor ---------------------------------


@pytest.fixture
def env_file(tmp_path: Path) -> Path:
    path = tmp_path / ".env"
    path.write_text("PRECURSOR_PORT=9100\n", encoding="utf-8")
    return path


def test_edit_text_on_macos_uses_textedit(monkeypatch: pytest.MonkeyPatch, env_file: Path) -> None:
    """`open` alone would ask which app opens a `.env`; `-t` is the text editor."""
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    seen = _record(monkeypatch)
    desktop.edit_text(env_file)
    assert seen == [["open", "-t", str(env_file)]]


def test_edit_text_on_linux_uses_xdg_open(monkeypatch: pytest.MonkeyPatch, env_file: Path) -> None:
    monkeypatch.setattr(desktop.sys, "platform", "linux")
    monkeypatch.setattr(desktop.os, "name", "posix")
    monkeypatch.setattr(desktop.shutil, "which", lambda name: f"/usr/bin/{name}")
    seen = _record(monkeypatch)
    desktop.edit_text(env_file)
    assert seen == [["xdg-open", str(env_file)]]


def test_edit_text_on_windows_uses_notepad_without_waiting(
    monkeypatch: pytest.MonkeyPatch, env_file: Path
) -> None:
    monkeypatch.setattr(desktop.sys, "platform", "win32")
    monkeypatch.setattr(desktop.os, "name", "nt")
    waited = _record(monkeypatch)
    spawned: list[list[str]] = []
    monkeypatch.setattr(desktop.subprocess, "Popen", lambda argv, **_: spawned.append(argv))
    desktop.edit_text(env_file)
    # Notepad runs until closed: started, never waited on.
    assert spawned == [["notepad.exe", str(env_file)]]
    assert waited == []


def test_edit_text_on_windows_reports_a_missing_notepad(
    monkeypatch: pytest.MonkeyPatch, env_file: Path
) -> None:
    monkeypatch.setattr(desktop.sys, "platform", "win32")
    monkeypatch.setattr(desktop.os, "name", "nt")

    def missing(argv: list[str], **_: Any) -> None:
        raise FileNotFoundError(2, "not found", argv[0])

    monkeypatch.setattr(desktop.subprocess, "Popen", missing)
    with pytest.raises(desktop.RevealError, match="Could not open"):
        desktop.edit_text(env_file)


def test_edit_text_reports_a_missing_file(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    seen = _record(monkeypatch)
    with pytest.raises(desktop.RevealError, match="no file"):
        desktop.edit_text(tmp_path / ".env")
    assert seen == []
    assert not (tmp_path / ".env").exists()


def test_edit_text_can_create_a_missing_file(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setattr(desktop.sys, "platform", "darwin")
    seen = _record(monkeypatch)
    path = tmp_path / "not" / "there" / ".env"
    desktop.edit_text(path, create_with="# Settings go here.\n")
    assert path.read_text(encoding="utf-8") == "# Settings go here.\n"
    assert seen == [["open", "-t", str(path)]]
    # An existing file is opened as it is.
    path.write_text("PRECURSOR_PORT=1\n", encoding="utf-8")
    desktop.edit_text(path, create_with="# Settings go here.\n")
    assert path.read_text(encoding="utf-8") == "PRECURSOR_PORT=1\n"


def test_edit_text_reports_a_file_it_cant_create(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    (tmp_path / "blocker").write_text("", encoding="utf-8")
    seen = _record(monkeypatch)
    with pytest.raises(desktop.RevealError, match="Could not create"):
        desktop.edit_text(tmp_path / "blocker" / ".env", create_with="#\n")
    assert seen == []

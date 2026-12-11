"""Start menu entries on Windows (#602), with PowerShell faked out."""

from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

import pytest

from precursor.backend import start_menu, tray

# Captured before conftest stubs it for every test.
_real_run_powershell = start_menu._run_powershell


class _FakeImage:
    def save(self, path: Path, **_kwargs: Any) -> None:
        Path(path).write_bytes(b"\x00\x00\x01\x00")


@pytest.fixture()
def windows(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> list[dict[str, str]]:
    """Pretend to be Windows; record each shortcut PowerShell is asked to make."""
    scripts = tmp_path / "Scripts"
    scripts.mkdir()
    (scripts / "python.exe").write_bytes(b"")
    (scripts / "pythonw.exe").write_bytes(b"")
    monkeypatch.setattr(start_menu.autostart.sys, "executable", str(scripts / "python.exe"))
    monkeypatch.setattr(start_menu, "supported", lambda: True)
    monkeypatch.setattr(start_menu, "folder", lambda: tmp_path / "Start Menu" / "Precursor")
    monkeypatch.setattr(start_menu, "_icon_path", lambda: tmp_path / "data" / "precursor.ico")

    # Pillow comes with the `tray` extra, which the Linux and macOS jobs don't
    # install: the real rendering has its own test below.
    monkeypatch.setattr(tray, "make_image", lambda _state: _FakeImage())

    calls: list[dict[str, str]] = []

    def fake_powershell(values: dict[str, str]) -> subprocess.CompletedProcess[str]:
        calls.append(values)
        Path(values["PRECURSOR_LNK_PATH"]).write_bytes(b"lnk")
        return subprocess.CompletedProcess([], 0, "", "")

    monkeypatch.setattr(start_menu, "_run_powershell", fake_powershell)
    return calls


def test_the_folder_is_in_the_users_start_menu() -> None:
    folder = start_menu.menu_folder("/Users/me/AppData/Roaming")
    assert folder.parts[-5:] == ("Microsoft", "Windows", "Start Menu", "Programs", "Precursor")
    assert folder.is_relative_to("/Users/me/AppData/Roaming")


def test_nothing_happens_outside_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(start_menu, "supported", lambda: False)
    assert start_menu.install() == []
    assert start_menu.uninstall() is False


def test_install_adds_the_tray_and_manager_windowless(
    windows: list[dict[str, str]], tmp_path: Path
) -> None:
    paths = start_menu.install()

    folder = start_menu.folder()
    assert paths == [folder / "Precursor Tray.lnk", folder / "Precursor Manager.lnk"]
    tray_lnk, manager = windows
    pythonw = str(tmp_path / "Scripts" / "pythonw.exe")
    assert tray_lnk["PRECURSOR_LNK_TARGET"] == pythonw
    assert tray_lnk["PRECURSOR_LNK_ARGS"] == "-P -m precursor.backend tray"
    assert manager["PRECURSOR_LNK_TARGET"] == pythonw
    assert manager["PRECURSOR_LNK_ARGS"] == "-P -m precursor.backend manager"
    # Where the login item runs the tray, so it reads the same `.env`.
    cwd = str(start_menu.autostart.ensure_working_dir(start_menu.TRAY.unit))
    assert tray_lnk["PRECURSOR_LNK_CWD"] == manager["PRECURSOR_LNK_CWD"] == cwd
    # The logo, rendered by the tray, outside the Start menu folder.
    icon = tmp_path / "data" / "precursor.ico"
    assert tray_lnk["PRECURSOR_LNK_ICON"] == str(icon)
    assert icon.read_bytes()[:4] == b"\x00\x00\x01\x00"
    assert sorted(p.name for p in folder.iterdir()) == [
        "Precursor Manager.lnk",
        "Precursor Tray.lnk",
    ]


def test_install_keeps_pythons_icon_without_pillow(
    windows: list[dict[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_pillow(_state: str) -> Any:
        raise ImportError("PIL")

    monkeypatch.setattr(tray, "make_image", no_pillow)
    start_menu.install()
    assert all(call["PRECURSOR_LNK_ICON"] == "" for call in windows)


def test_a_powershell_failure_is_reported(
    windows: list[dict[str, str]], monkeypatch: pytest.MonkeyPatch
) -> None:
    def failing(_values: dict[str, str]) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess([], 1, "", "Access is denied.")

    monkeypatch.setattr(start_menu, "_run_powershell", failing)
    with pytest.raises(start_menu.StartMenuError, match="Access is denied"):
        start_menu.install()


def test_uninstall_removes_the_entries_and_icon(
    windows: list[dict[str, str]], tmp_path: Path
) -> None:
    start_menu.install()
    assert start_menu.uninstall() is True
    assert not start_menu.folder().exists()
    assert not (tmp_path / "data" / "precursor.ico").exists()
    assert start_menu.uninstall() is False


def test_uninstall_keeps_the_users_own_files(windows: list[dict[str, str]]) -> None:
    start_menu.install()
    own = start_menu.folder() / "My notes.lnk"
    own.write_bytes(b"mine")
    assert start_menu.uninstall() is True
    assert sorted(p.name for p in start_menu.folder().iterdir()) == ["My notes.lnk"]


def test_the_icon_is_the_tray_logo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pytest.importorskip("PIL")
    monkeypatch.setattr(start_menu, "_icon_path", lambda: tmp_path / "precursor.ico")
    assert start_menu._write_icon() == str(tmp_path / "precursor.ico")
    assert (tmp_path / "precursor.ico").read_bytes()[:4] == b"\x00\x00\x01\x00"


def test_service_install_survives_a_shortcut_failure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from precursor.backend import service_cli

    def failing() -> list[Path]:
        raise start_menu.StartMenuError("Could not create Precursor Tray.lnk: denied")

    monkeypatch.setattr(start_menu, "install", failing)
    service_cli._install_start_menu()  # must not raise: the login items matter more
    assert "Start menu entries skipped" in capsys.readouterr().out


def test_powershell_gets_the_values_without_an_inherited_psmodulepath(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    def fake_run(command: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        seen.update(kwargs, command=command)
        return subprocess.CompletedProcess(command, 0, "", "")

    monkeypatch.setenv("PSModulePath", r"C:\Program Files\PowerShell\7\Modules")
    monkeypatch.setattr(start_menu.subprocess, "run", fake_run)
    _real_run_powershell({"PRECURSOR_LNK_PATH": r"C:\Menu\Précursor Tray.lnk"})

    assert seen["command"][0] == "powershell.exe"
    assert seen["env"]["PRECURSOR_LNK_PATH"] == r"C:\Menu\Précursor Tray.lnk"
    assert not any(k.upper() == "PSMODULEPATH" for k in seen["env"])
    assert seen["errors"] == "replace"

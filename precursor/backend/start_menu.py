"""Start menu entries on Windows (#602).

Once the tray is quit, a Windows user otherwise gets it back only at the next
login or from a terminal. ``precursor service install`` therefore adds a
*Precursor* folder to the user's Start menu, with the tray and Precursor
Manager, both launched the way the login item launches the tray: this
environment's ``pythonw``, so no console window opens. Searching "Precursor"
then finds them.

The shortcuts are created with ``WScript.Shell`` from PowerShell, which every
Windows has, rather than a COM binding as a new dependency. They point at the
``uv tool`` environment, which an update recreates at the same path, so they
survive updates. The tray refuses to run twice (``tray._claim_single_instance``),
so starting it from here while it runs is harmless.
"""

from __future__ import annotations

import contextlib
import os
import subprocess
from dataclasses import dataclass
from pathlib import Path

from precursor.backend import autostart, winproc

FOLDER = "Precursor"
ICON_FILENAME = "precursor.ico"
_ICON_SIZES = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64)]
_TIMEOUT_SECONDS = 30

# Values travel in environment variables, never spliced into the script, so a
# path with a quote or a space can't break (or inject into) the command.
_CREATE_SCRIPT = """
$ErrorActionPreference = 'Stop'
$link = (New-Object -ComObject WScript.Shell).CreateShortcut($env:PRECURSOR_LNK_PATH)
$link.TargetPath = $env:PRECURSOR_LNK_TARGET
$link.Arguments = $env:PRECURSOR_LNK_ARGS
$link.WorkingDirectory = $env:PRECURSOR_LNK_CWD
$link.Description = $env:PRECURSOR_LNK_DESCRIPTION
if ($env:PRECURSOR_LNK_ICON) { $link.IconLocation = $env:PRECURSOR_LNK_ICON }
$link.Save()
"""


class StartMenuError(RuntimeError):
    """A shortcut could not be created; the message is safe to show."""


@dataclass(frozen=True)
class Entry:
    """One shortcut in the Precursor folder."""

    name: str
    description: str
    unit: autostart.Unit

    @property
    def filename(self) -> str:
        return f"{self.name}.lnk"


TRAY = Entry("Precursor Tray", "Show the Precursor icon in the notification area", autostart.TRAY)
MANAGER = Entry(
    "Precursor Manager",
    "Start, stop and open your Precursor instances",
    autostart.Unit(key="manager", title="Precursor Manager", args=("manager",)),
)
ENTRIES = (TRAY, MANAGER)


def supported() -> bool:
    """Whether this platform has a Start menu to add entries to."""
    return os.name == "nt"


def menu_folder(appdata: str | None) -> Path:
    """The Precursor folder in the Start menu of the user whose ``%APPDATA%`` this is."""
    root = Path(appdata) if appdata else Path.home() / "AppData" / "Roaming"
    return root / "Microsoft" / "Windows" / "Start Menu" / "Programs" / FOLDER


def folder() -> Path:
    """This user's Precursor folder in the Start menu."""
    return menu_folder(os.environ.get("APPDATA"))


def _icon_path() -> Path:
    """Beside the tray's own state, in the default instance's data directory.

    Not in the Start menu folder, where Windows would list the file itself,
    and not in the tool environment, which an update recreates.
    """
    from precursor.backend import instances

    return Path(instances.default_instance().data_dir).resolve() / ICON_FILENAME


def _write_icon() -> str | None:
    """Render the tray's logo as an ``.ico``; ``None`` keeps Python's icon."""
    from precursor.backend import tray

    path = _icon_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tray.make_image("running").save(path, format="ICO", sizes=_ICON_SIZES)
    except (ImportError, OSError, ValueError):
        return None
    return str(path)


def _run_powershell(values: dict[str, str]) -> subprocess.CompletedProcess[str]:
    """Run :data:`_CREATE_SCRIPT` with ``values`` in its environment (stubbed by the tests)."""
    # A PSModulePath inherited from PowerShell 7 can stop Windows PowerShell
    # from loading the module `New-Object` lives in.
    env = {k: v for k, v in os.environ.items() if k.upper() != "PSMODULEPATH"}
    return subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _CREATE_SCRIPT],
        env={**env, **values},
        capture_output=True,
        text=True,
        # Its errors come in the console code page, not the ANSI one `text` assumes.
        errors="replace",
        timeout=_TIMEOUT_SECONDS,
        check=False,
        **winproc.no_window(),
    )


def _create(entry: Entry, icon: str | None) -> Path:
    argv = autostart.windows_command(entry.unit)
    path = folder() / entry.filename
    try:
        # Where the login item runs it too: settings read `.env` from there.
        cwd = autostart.ensure_working_dir(entry.unit)
    except (OSError, autostart.AutostartError) as exc:
        raise StartMenuError(f"Could not create {entry.filename}: {exc}") from exc
    values = {
        "PRECURSOR_LNK_PATH": str(path),
        "PRECURSOR_LNK_TARGET": argv[0],
        "PRECURSOR_LNK_ARGS": subprocess.list2cmdline(argv[1:]),
        "PRECURSOR_LNK_CWD": str(cwd),
        "PRECURSOR_LNK_DESCRIPTION": entry.description,
        "PRECURSOR_LNK_ICON": icon or "",
    }
    try:
        result = _run_powershell(values)
    except (OSError, subprocess.SubprocessError) as exc:
        raise StartMenuError(f"Could not create {entry.filename}: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout).strip()[-300:]
        raise StartMenuError(f"Could not create {entry.filename}: {detail}")
    return path


def install() -> list[Path]:
    """Create (or refresh) the entries; nothing outside Windows."""
    if not supported():
        return []
    try:
        folder().mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        raise StartMenuError(f"Could not create {folder()}: {exc}") from exc
    icon = _write_icon()
    return [_create(entry, icon) for entry in ENTRIES]


def uninstall() -> bool:
    """Remove the entries this module made; whether any was there.

    Only its own shortcuts: the folder goes too only once nothing else is in
    it, since a user may keep their own files in a folder named "Precursor".
    """
    if not supported():
        return False
    target = folder()
    removed = False
    for entry in ENTRIES:
        with contextlib.suppress(OSError):
            (target / entry.filename).unlink()
            removed = True
    with contextlib.suppress(OSError):
        target.rmdir()  # only when empty
    with contextlib.suppress(OSError):
        _icon_path().unlink(missing_ok=True)
    return removed

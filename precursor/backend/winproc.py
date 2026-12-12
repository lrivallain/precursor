"""Windows process plumbing that POSIX gets for free.

The background app leans on a few process primitives — "is this pid alive",
"ask it to stop", "start it detached", "only one of me" — that POSIX answers
with a signal or a session. Windows answers each differently, and the obvious
translations are the wrong ones for a *windowless* app:

* shelling out to ``tasklist``/``taskkill`` from the tray (a ``pythonw``
  process with no console) flashes a console window on every call, and the tray
  polls every few seconds;
* ``taskkill`` without ``/F`` cannot stop a process that owns no window, so
  "stop" used to wait out its whole timeout and then kill the app hard;
* a ``DETACHED_PROCESS`` child has no console at all, so every ``git``/``gh``
  it runs pops up a console window of its own.

Everything here is importable on any platform; the Windows APIs are only
touched inside the functions, and callers branch on ``os.name`` first.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from typing import Any, NamedTuple, TypedDict

CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_NO_WINDOW = 0x08000000
DETACHED_PROCESS = 0x00000008
CREATE_BREAKAWAY_FROM_JOB = 0x01000000

_SYNCHRONIZE = 0x00100000
_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_WAIT_TIMEOUT = 0x00000102
_ERROR_ACCESS_DENIED = 5
_ERROR_ALREADY_EXISTS = 183
_ERROR_NO_MORE_FILES = 18
_TH32CS_SNAPPROCESS = 0x00000002
_INVALID_HANDLE = ctypes.c_void_p(-1).value

# Run by a throwaway interpreter, because delivering a console control event
# means *joining* the target's console — which the caller must not do to its
# own. The group id is the target's pid: `detached()` makes it a process-group
# leader, so the event reaches the app and its children but not this helper.
_INTERRUPT_SCRIPT = (
    "import ctypes, sys\n"
    "k = ctypes.WinDLL('kernel32', use_last_error=True)\n"
    "pid = int(sys.argv[1])\n"
    "k.FreeConsole()\n"
    "ok = k.AttachConsole(pid) and k.GenerateConsoleCtrlEvent(1, pid)\n"
    "sys.exit(0 if ok else 1)\n"
)


class NoWindowKwargs(TypedDict, total=False):
    creationflags: int


class DetachedKwargs(TypedDict, total=False):
    creationflags: int
    start_new_session: bool


def no_window() -> NoWindowKwargs:
    """``Popen`` kwargs that keep a console program from flashing a window.

    Only matters when the caller has no console of its own (the tray, a login
    item) — a child then gets a brand-new, visible one. Harmless otherwise.
    """
    if os.name != "nt":
        return {}
    return {"creationflags": CREATE_NO_WINDOW}


def detached() -> DetachedKwargs:
    """``Popen`` kwargs for a background child that must outlive its parent.

    On Windows that is a hidden console of its own (``CREATE_NO_WINDOW``) in a
    new process group. The hidden console is inherited by everything the app
    runs, so its ``git``/``gh``/MCP children stay invisible too; the process
    group is what :func:`interrupt` addresses to stop it gracefully.
    """
    if os.name != "nt":
        return {"start_new_session": True}
    return {"creationflags": CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW}


def console_interpreter() -> str:
    """This environment's console Python, even when running under ``pythonw``.

    The login item and the tray run ``pythonw``, and a GUI-subsystem program
    gets no console from ``CREATE_NO_WINDOW`` — so an instance spawned with it
    would have none to hide its children's windows in, and none for
    :func:`interrupt` to attach to. ``python.exe`` sits right beside it.
    """
    executable = Path(sys.executable)
    if os.name == "nt" and executable.name.lower() == "pythonw.exe":
        console = executable.with_name("python.exe")
        if console.is_file():
            return str(console)
    return sys.executable


def spawn_detached(argv: list[str], **kwargs: Any) -> subprocess.Popen[bytes]:
    """``Popen`` a background child with :func:`detached`, escaping job objects.

    Some terminals (and SSH sessions) run everything inside a Windows job that
    kills its members when the terminal closes, which would take a background
    instance down with the window that happened to start it. Breaking away is
    only allowed when the job permits it, so a refusal falls back to a plain
    spawn rather than failing the start.
    """
    options: dict[str, Any] = {**detached(), **kwargs}
    if os.name != "nt":
        return subprocess.Popen(argv, **options)
    try:  # pragma: no cover - Windows-only path
        return subprocess.Popen(
            argv,
            **{**options, "creationflags": options["creationflags"] | CREATE_BREAKAWAY_FROM_JOB},
        )
    except PermissionError:  # pragma: no cover - Windows-only path
        return subprocess.Popen(argv, **options)


@lru_cache(maxsize=1)
def _kernel32() -> Any:  # pragma: no cover - Windows-only path
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)  # type: ignore[attr-defined]
    # Handles are pointer-sized; the ctypes default (a C int) truncates them on
    # 64-bit Windows.
    k.OpenProcess.restype = wintypes.HANDLE
    k.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    k.WaitForSingleObject.restype = wintypes.DWORD
    k.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    k.CloseHandle.restype = wintypes.BOOL
    k.CloseHandle.argtypes = (wintypes.HANDLE,)
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k.CreateToolhelp32Snapshot.argtypes = (wintypes.DWORD, wintypes.DWORD)
    k.Process32FirstW.restype = wintypes.BOOL
    k.Process32NextW.restype = wintypes.BOOL
    k.QueryFullProcessImageNameW.restype = wintypes.BOOL
    k.QueryFullProcessImageNameW.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    )
    k.CreateMutexW.restype = wintypes.HANDLE
    k.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    k.OpenMutexW.restype = wintypes.HANDLE
    k.OpenMutexW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    return k


def pid_alive(pid: int) -> bool:  # pragma: no cover - Windows-only path
    """Whether ``pid`` is a running process, without spawning anything."""
    if pid <= 0:
        return False
    k = _kernel32()
    handle = k.OpenProcess(_SYNCHRONIZE | _PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        # Exists, but belongs to someone we may not inspect.
        return bool(ctypes.get_last_error() == _ERROR_ACCESS_DENIED)  # type: ignore[attr-defined]
    try:
        return bool(k.WaitForSingleObject(handle, 0) == _WAIT_TIMEOUT)
    finally:
        k.CloseHandle(handle)


def interrupt(pid: int, *, timeout: float = 15.0) -> bool:  # pragma: no cover - Windows-only
    """Send Ctrl+Break to ``pid``'s process group — Windows' closest SIGTERM.

    uvicorn treats ``SIGBREAK`` like ``SIGTERM``: it drains requests, runs the
    lifespan shutdown and exits, which is what lets the database and agent
    sessions close cleanly. Returns whether the event was delivered; the caller
    still has to wait for the process to go, and escalate if it doesn't.
    """
    try:
        result = subprocess.run(
            [console_interpreter(), "-I", "-S", "-c", _INTERRUPT_SCRIPT, str(pid)],
            capture_output=True,
            check=False,
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def kill_tree(pid: int, *, force: bool = True) -> None:
    """``taskkill`` ``pid`` and its children, without a console flash."""
    cmd = ["taskkill", "/PID", str(pid), "/T"]
    if force:
        cmd.append("/F")
    subprocess.run(cmd, check=False, capture_output=True, **no_window())


def acquire_single_instance(name: str) -> Any | None:  # pragma: no cover - Windows-only path
    """Hold a named mutex for this process's lifetime; ``None`` if taken.

    The kernel releases it when the process dies, however it dies — which a pid
    file can't promise. Keep the returned handle referenced for as long as the
    claim should hold.
    """
    k = _kernel32()
    handle = k.CreateMutexW(None, False, name)
    if not handle:
        return None
    if ctypes.get_last_error() == _ERROR_ALREADY_EXISTS:  # type: ignore[attr-defined]
        k.CloseHandle(handle)
        return None
    return handle


def single_instance_held(name: str) -> bool:  # pragma: no cover - Windows-only path
    """Whether some live process holds :func:`acquire_single_instance` ``name``."""
    k = _kernel32()
    handle = k.OpenMutexW(_SYNCHRONIZE, False, name)
    if not handle:
        return False
    k.CloseHandle(handle)
    return True


def release(handle: Any) -> None:  # pragma: no cover - Windows-only path
    """Give up a claim made with :func:`acquire_single_instance`."""
    _kernel32().CloseHandle(handle)


class ProcessInfo(NamedTuple):
    pid: int
    parent: int
    exe: str


def _image_path(k: Any, pid: int) -> str:  # pragma: no cover - Windows-only path
    from ctypes import wintypes

    handle = k.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(32768)
        buffer = ctypes.create_unicode_buffer(size.value)
        ok = k.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size))
        return buffer.value if ok else ""
    finally:
        k.CloseHandle(handle)


def processes() -> list[ProcessInfo]:  # pragma: no cover - Windows-only path
    """Every process with its parent and executable path, without spawning anything.

    The path is empty for a process we may not inspect (another session's).
    """
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = (
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.c_size_t),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", wintypes.LONG),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", wintypes.WCHAR * 260),
        )

    k = _kernel32()
    k.Process32FirstW.argtypes = k.Process32NextW.argtypes = (
        wintypes.HANDLE,
        ctypes.POINTER(Entry),
    )
    snapshot = k.CreateToolhelp32Snapshot(_TH32CS_SNAPPROCESS, 0)
    if not snapshot or snapshot == _INVALID_HANDLE:
        # Not an empty list: a caller that stops what it finds would go on as if
        # nothing ran.
        raise ctypes.WinError(ctypes.get_last_error())  # type: ignore[attr-defined]
    found: list[ProcessInfo] = []
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        more = k.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            pid = int(entry.th32ProcessID)
            found.append(ProcessInfo(pid, int(entry.th32ParentProcessID), _image_path(k, pid)))
            more = k.Process32NextW(snapshot, ctypes.byref(entry))
        # Only running out of entries is a complete list.
        error = ctypes.get_last_error()  # type: ignore[attr-defined]
        if error != _ERROR_NO_MORE_FILES:
            raise ctypes.WinError(error)  # type: ignore[attr-defined]
    finally:
        k.CloseHandle(snapshot)
    return found


def running_from(root: Path | str, table: list[ProcessInfo], *, keep: int) -> list[ProcessInfo]:
    """The processes whose executable lives under ``root``, bar ``keep`` and its ancestors.

    A venv's ``pythonw.exe`` is a launcher that starts the base interpreter as a
    child, so the process that runs the app can have a parent inside the
    environment: killing that parent's tree would take the caller with it.
    """
    prefix = os.path.normcase(os.path.normpath(str(root))) + os.sep
    parents = {p.pid: p.parent for p in table}
    spared = {keep}
    pid = keep
    while pid in parents and parents[pid] not in spared:
        pid = parents[pid]
        spared.add(pid)
    return [p for p in table if p.pid not in spared and os.path.normcase(p.exe).startswith(prefix)]

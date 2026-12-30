"""The MCP server a satellite serves to its gateway, within its policy.

Paths are absolute paths on the satellite's machine, inside a shared root.
The read tools say so in their ``readOnlyHint``; writing and running commands
don't, so the gateway's approvals ask for them (a satellite is third-party to
the gateway's audit of built-in tools). File work runs in a thread: a long
search must not stall the link's heartbeat.
"""

from __future__ import annotations

import base64
import contextlib
import fnmatch
import os
import platform
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

import anyio
from mcp.server.mcpserver import MCPServer
from mcp_types import CallToolResult, TextContent, ToolAnnotations

from precursor.backend.services.cmd_runner import (
    DEFAULT_CPUS,
    DEFAULT_IMAGE,
    DEFAULT_MAX_OUTPUT_BYTES,
    DEFAULT_MEMORY,
    DEFAULT_PIDS_LIMIT,
    CmdRunnerConfig,
    run_in_sandbox,
)
from precursor.backend.services.satellite_node.policy import Policy, PolicyError, load, locate

_MAX_ENTRIES = 500
_MAX_MATCHES = 500
_MAX_FILES_SCANNED = 5_000
_LINE_PREVIEW = 300
_READ = ToolAnnotations(readOnlyHint=True)
_CHANGE = ToolAnnotations(readOnlyHint=False, destructiveHint=True)


def _list_dir(policy: Policy, path: str) -> dict[str, Any]:
    target = locate(policy, path)
    if not target.is_dir():
        raise PolicyError(f"{path} is not a folder.")
    children = sorted(target.iterdir(), key=lambda c: c.name.lower())
    entries = []
    for child in children[:_MAX_ENTRIES]:
        is_dir = child.is_dir()
        try:
            size = None if is_dir else child.stat().st_size
        except OSError:
            size = None
        entries.append({"name": child.name, "type": "dir" if is_dir else "file", "size": size})
    return {"path": str(target), "entries": entries, "truncated": len(children) > _MAX_ENTRIES}


def _slice(
    policy: Policy, path: str, offset: int, max_bytes: int | None
) -> tuple[Path, int, bytes, bool]:
    """A file's bytes from ``offset``, up to the policy's limit: (file, offset, data, cut)."""
    target = locate(policy, path)
    if not target.is_file():
        raise PolicyError(f"{path} is not a file.")
    if max_bytes is not None and max_bytes < 1:
        raise PolicyError("max_bytes must be at least 1.")
    cap = min(max_bytes or policy.max_read_bytes, policy.max_read_bytes)
    start = max(offset, 0)
    with target.open("rb") as handle:
        handle.seek(start)
        data = handle.read(cap + 1)
    return target, start, data[:cap], len(data) > cap


def _read_file(policy: Policy, path: str, offset: int, max_bytes: int | None) -> dict[str, Any]:
    target, start, data, cut = _slice(policy, path, offset, max_bytes)
    return {
        "path": str(target),
        "size": target.stat().st_size,
        "offset": start,
        "content": data.decode("utf-8", errors="replace"),
        "truncated": cut,
    }


def _read_bytes(policy: Policy, path: str, offset: int, max_bytes: int | None) -> dict[str, Any]:
    """Any file, as base64: what the gateway's Files shows an image or a PDF with."""
    target, start, data, cut = _slice(policy, path, offset, max_bytes)
    return {
        "path": str(target),
        "size": target.stat().st_size,
        "offset": start,
        "base64": base64.b64encode(data).decode("ascii"),
        "truncated": cut,
    }


def _matches_in(file: Path, regex: re.Pattern[str], budget: int) -> list[dict[str, Any]]:
    """At most ``budget`` matching lines of ``file``."""
    found: list[dict[str, Any]] = []
    with file.open("r", encoding="utf-8", errors="replace") as handle:
        for number, line in enumerate(handle, start=1):
            if regex.search(line):
                found.append({"path": str(file), "line": number, "text": line[:_LINE_PREVIEW]})
                if len(found) >= budget:
                    break
    return found


def _searchable(policy: Policy, folder: Path, glob: str) -> list[Path]:
    """Files under ``folder`` matching ``glob``, still inside the policy once resolved."""
    files: list[Path] = []
    walked = 0
    for dirpath, _dirnames, filenames in os.walk(folder):
        for name in filenames:
            walked += 1
            if walked > _MAX_FILES_SCANNED:
                return files
            if not fnmatch.fnmatch(name, glob):
                continue
            file = Path(dirpath) / name
            try:
                real = locate(policy, str(file))
                if real.is_file() and real.stat().st_size <= policy.max_read_bytes:
                    files.append(real)
            except (PolicyError, OSError):
                continue  # a link out of the roots, or a file gone mid-walk
    return files


def _search_files(
    policy: Policy, path: str, pattern: str, glob: str, max_results: int
) -> dict[str, Any]:
    folder = locate(policy, path)
    if not folder.is_dir():
        raise PolicyError(f"{path} is not a folder.")
    try:
        regex = re.compile(pattern)
    except re.error as exc:
        raise PolicyError(f"Invalid pattern: {exc}") from exc
    limit = max(1, min(max_results, _MAX_MATCHES))
    matches: list[dict[str, Any]] = []
    for file in _searchable(policy, folder, glob or "*"):
        try:
            matches.extend(_matches_in(file, regex, limit + 1 - len(matches)))
        except OSError:
            continue
        if len(matches) > limit:
            return {"matches": matches[:limit], "truncated": True}
    return {"matches": matches, "truncated": False}


def _write_file(policy: Policy, path: str, content: str, overwrite: bool) -> dict[str, Any]:
    data = content.encode("utf-8")
    if len(data) > policy.max_write_bytes:
        raise PolicyError(f"Content is over this satellite's {policy.max_write_bytes}-byte limit.")
    target = locate(policy, path, write=True)
    if target.is_dir():
        raise PolicyError(f"{path} is a folder.")
    existed = target.exists()
    if existed and not overwrite:
        raise PolicyError(f"{path} already exists; pass overwrite=true to replace it.")
    target.parent.mkdir(parents=True, exist_ok=True)
    # A fresh name, created exclusively: an existing file or link there is never followed.
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".precursor-")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        _publish(tmp, target, overwrite)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)  # gone already once replaced
    return {"path": str(target), "bytes": len(data), "overwritten": existed}


def _publish(tmp: str, target: Path, overwrite: bool) -> None:
    """Put the written file in place; without ``overwrite``, never over another file.

    ``exists()`` was checked earlier, but a file can appear since: a hard link
    is created only where nothing is, atomically.
    """
    if overwrite:
        os.replace(tmp, target)
        return
    try:
        try:
            os.link(tmp, target)
        except FileExistsError:
            raise
        except OSError:
            # No hard links on this filesystem (FAT, some shares): create the
            # file exclusively instead, which can't replace one either.
            with open(target, "xb") as out, open(tmp, "rb") as src:
                out.write(src.read())
    except FileExistsError as exc:
        raise PolicyError(f"{target} was just created by something else; not replaced.") from exc


def _shell(command: str) -> list[str]:
    if sys.platform == "win32":
        return ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command]
    # A login shell, so the user's PATH (Homebrew and the like) is there.
    return [os.environ.get("SHELL") or "/bin/sh", "-lc", command]


def clean_env() -> dict[str, str]:
    """The environment of a command: this process's, minus Precursor's own settings."""
    return {k: v for k, v in os.environ.items() if not k.upper().startswith("PRECURSOR_")}


def _host_config(timeout: int) -> CmdRunnerConfig:
    return CmdRunnerConfig(
        jail=False,
        image=DEFAULT_IMAGE,
        network=True,
        timeout_seconds=timeout,
        max_output_bytes=DEFAULT_MAX_OUTPUT_BYTES,
        memory=DEFAULT_MEMORY,
        pids_limit=DEFAULT_PIDS_LIMIT,
        cpus=DEFAULT_CPUS,
    )


def build_server(data_dir: str | Path) -> MCPServer:
    """The satellite's MCP server; the policy is read again on every call."""
    mcp = MCPServer(
        "satellite",
        instructions=(
            "Tools of another machine (a satellite). Paths are absolute paths on that "
            "machine, inside the folders it shares: call list_roots first."
        ),
    )

    @mcp.tool(annotations=_READ)
    def list_roots() -> dict[str, Any]:
        """The folders this machine shares, and whether writing and commands are on in each."""
        return {"machine": platform.node(), "os": platform.system(), **load(data_dir).summary()}

    @mcp.tool(annotations=_READ)
    async def list_dir(path: str) -> dict[str, Any]:
        """List a shared folder: names, types and sizes."""
        return await anyio.to_thread.run_sync(_list_dir, load(data_dir), path)

    @mcp.tool(annotations=_READ)
    async def read_file(path: str, offset: int = 0, max_bytes: int | None = None) -> dict[str, Any]:
        """Read a text file from a shared folder, from ``offset``, up to the policy's limit."""
        return await anyio.to_thread.run_sync(_read_file, load(data_dir), path, offset, max_bytes)

    @mcp.tool(annotations=_READ)
    async def read_bytes(
        path: str, offset: int = 0, max_bytes: int | None = None
    ) -> CallToolResult:
        """Read any file from a shared folder as base64 (an image, a PDF), up to the limit."""
        answer = await anyio.to_thread.run_sync(
            _read_bytes, load(data_dir), path, offset, max_bytes
        )
        # Structured only: a dict result is also sent as JSON text, which would
        # double the base64 and cross the link's 8 MB frame from about 3 MB.
        note = f"{len(answer['base64'])} base64 characters of {answer['path']}"
        return CallToolResult(
            content=[TextContent(type="text", text=note)], structured_content=answer
        )

    @mcp.tool(annotations=_READ)
    async def search_files(
        path: str, pattern: str, glob: str = "*", max_results: int = 100
    ) -> dict[str, Any]:
        """Search the files under a shared folder for a regular expression."""
        policy = load(data_dir)
        return await anyio.to_thread.run_sync(
            _search_files, policy, path, pattern, glob, max_results
        )

    @mcp.tool(annotations=_CHANGE)
    async def write_file(path: str, content: str, overwrite: bool = False) -> dict[str, Any]:
        """Write a text file in a shared folder where writing is on."""
        policy = load(data_dir)
        return await anyio.to_thread.run_sync(_write_file, policy, path, content, overwrite)

    @mcp.tool(annotations=_CHANGE)
    async def run_command(
        command: str, cwd: str, timeout_seconds: int | None = None
    ) -> dict[str, Any]:
        """Run a shell command on this machine, in a shared folder where commands are on."""
        policy = load(data_dir)
        work = locate(policy, cwd, commands=True)
        if not work.is_dir():
            raise PolicyError(f"{cwd} is not a folder.")
        cap = policy.command_timeout_seconds
        timeout = min(timeout_seconds or cap, cap)
        result = await run_in_sandbox(
            inner_argv=_shell(command),
            workdir=work,
            config=_host_config(timeout),
            timeout=timeout,
            env=clean_env(),
        )
        return {
            "exit_code": result.exit_code,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "timed_out": result.timed_out,
            "truncated": result.truncated,
            "cwd": str(work),
        }

    return mcp

"""Named instances: several Precursors side by side, each with its own state.

An instance is a data directory (database, workspaces, blobs, logs, runtime
state) plus the ``.env`` inside it, which pins its port. ``default`` is the
install as it has always been; named ones (``work``, ``personal``...) live under
``<root>/instances/<name>/`` and are listed in ``<root>/instances.json``.

The instance is chosen *before* settings load (``--instance`` or
``PRECURSOR_INSTANCE``), by exporting the variables the settings read. That way
everything downstream (the supervisor, the stdio MCP servers that inherit the
environment, the detached child) resolves the same instance without each one
being taught about the registry.

Stdlib + ``config`` only: this runs first thing in ``main()``.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from precursor.backend.config import get_settings, is_source_checkout, user_data_dir

DEFAULT = "default"
INSTANCE_ENV_VAR = "PRECURSOR_INSTANCE"
ENV_FILE_ENV_VAR = "PRECURSOR_ENV_FILE"
_PORT_ENV_VAR = "PRECURSOR_PORT"
_DATA_DIR_ENV_VAR = "PRECURSOR_DATA_DIR"
_DATABASE_ENV_VAR = "PRECURSOR_DATABASE_URL"
# What `select` exports for a named instance, and clears again for `default`.
_EXPORTED = (
    INSTANCE_ENV_VAR,
    _DATA_DIR_ENV_VAR,
    _DATABASE_ENV_VAR,
    ENV_FILE_ENV_VAR,
    "PRECURSOR_INSTANCE_COLOR",
)
_MAX_PORT = 65535
_REGISTRY_FILENAME = "instances.json"
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
# How far `add` scans for a free port above the highest one already taken.
_PORT_SCAN = 100


class InstanceError(ValueError):
    """An instance name or port that can't be used."""


@dataclass(frozen=True)
class Instance:
    name: str
    data_dir: str
    color: str = ""

    @property
    def env_file(self) -> Path:
        return Path(self.data_dir) / ".env"

    @property
    def database_url(self) -> str:
        # Explicit, rather than derived from `data_dir` by the settings: an
        # install that already points PRECURSOR_DATA_DIR elsewhere keeps its
        # database where it is.
        return f"sqlite+aiosqlite:///{(Path(self.data_dir) / 'precursor.db').as_posix()}"


def root() -> Path:
    """Where the registry and the named instances' directories live.

    The *default* data location, whatever overrides are in effect: a checkout's
    ``.precursor`` (anchored at the repo, not the caller's directory) or the
    per-user data directory of an installed wheel.
    """
    if is_source_checkout():
        return Path(__file__).resolve().parents[2] / ".precursor"
    return user_data_dir()


def _registry_path() -> Path:
    return root() / _REGISTRY_FILENAME


def _default_env_file() -> Path:
    # The supervisor runs `default` in the repo root (checkout) or its data
    # directory (installed); that is the `.env` it reads.
    return root().parent / ".env" if is_source_checkout() else root() / ".env"


def validate_name(name: str) -> str:
    if name == DEFAULT:
        raise InstanceError(f"'{DEFAULT}' is the built-in instance and can't be added or removed.")
    if not _NAME_RE.match(name):
        raise InstanceError(
            f"Invalid instance name {name!r}: use 1-32 lowercase letters, digits or dashes."
        )
    return name


def named() -> list[Instance]:
    """The registered named instances (not ``default``), in registry order."""
    try:
        raw = json.loads(_registry_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out: list[Instance] = []
    for item in raw.get("instances", []) if isinstance(raw, dict) else []:
        with contextlib.suppress(KeyError, TypeError):
            out.append(
                Instance(
                    name=str(item["name"]),
                    data_dir=str(item["data_dir"]),
                    color=str(item.get("color") or ""),
                )
            )
    return out


def _save(items: Sequence[Instance]) -> None:
    path = _registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(
        json.dumps({"instances": [asdict(i) for i in items]}, indent=2) + "\n", encoding="utf-8"
    )
    os.replace(tmp, path)


def _default_setting(key: str) -> str | None:
    """A setting of the ``default`` instance, as its own process would see it.

    The environment counts only when this process *is* the default instance:
    in a named one, those variables are the named instance's (see :func:`select`).
    """
    if not os.environ.get(INSTANCE_ENV_VAR, "").strip():
        value = os.environ.get(key, "").strip()
        if value:
            return value
    return env_file_value(_default_env_file(), key)


def default_instance() -> Instance:
    configured = _default_setting(_DATA_DIR_ENV_VAR)
    if not configured:
        return Instance(name=DEFAULT, data_dir=str(root()))
    # Relative paths resolve where the supervisor runs `default` (see _default_env_file).
    return Instance(name=DEFAULT, data_dir=str((_default_env_file().parent / configured).resolve()))


def all_instances() -> list[Instance]:
    return [default_instance(), *named()]


def find(name: str) -> Instance | None:
    if name == DEFAULT:
        return default_instance()
    return next((i for i in named() if i.name == name), None)


def env_file_value(path: Path, name: str) -> str | None:
    """The value of an uncommented ``NAME=value`` line in a ``.env``, if any."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        key, sep, value = line.strip().partition("=")
        if sep and key.strip().upper() == name:
            return value.strip().strip("\"'")
    return None


def _as_port(raw: str | None) -> int | None:
    try:
        return int(raw) if raw is not None else None
    except ValueError:
        return None


def env_file_port(path: Path) -> int | None:
    """The port assigned by an uncommented ``PRECURSOR_PORT`` line, if any."""
    return _as_port(env_file_value(path, _PORT_ENV_VAR))


def port_of(instance: Instance) -> int:
    if instance.name == DEFAULT:
        port = _as_port(_default_setting(_PORT_ENV_VAR))
    else:
        port = env_file_port(instance.env_file)
    if port is not None:
        return port
    default: int = type(get_settings()).model_fields["port"].default
    return default


def port_in_use(port: int) -> bool:
    from precursor.backend.__main__ import _port_free

    return not _port_free("127.0.0.1", port)


def running_url(instance: Instance) -> str | None:
    """The URL recorded in the instance's ``runtime.json``, if its process lives."""
    from precursor.backend.supervisor import pid_alive

    try:
        raw = json.loads((Path(instance.data_dir) / "runtime.json").read_text(encoding="utf-8"))
        pid, url = int(raw["pid"]), str(raw["url"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return url if pid_alive(pid) else None


def _pick_port(taken: set[int], requested: int | None) -> int:
    if requested is not None:
        if not 1 <= requested <= _MAX_PORT:
            raise InstanceError(f"Port {requested} is out of range (1-{_MAX_PORT}).")
        if requested in taken:
            raise InstanceError(f"Port {requested} is already used by another instance.")
        if port_in_use(requested):
            raise InstanceError(f"Port {requested} is in use on this machine.")
        return requested
    start = max(taken) + 1
    stop = min(start + _PORT_SCAN, _MAX_PORT + 1)
    for port in range(start, stop):
        if port not in taken and not port_in_use(port):
            return port
    raise InstanceError(f"No free port from {start} on; pass --port.")


def add(name: str, *, port: int | None = None, color: str = "") -> tuple[Instance, int]:
    """Register ``name`` with its own data directory and a port no other instance uses."""
    validate_name(name)
    existing = named()
    if any(i.name == name for i in existing):
        raise InstanceError(f"Instance {name!r} already exists.")
    instance = Instance(name=name, data_dir=str(root() / "instances" / name), color=color)
    # A directory kept by an earlier `remove` brings its port back: check it too.
    kept = env_file_port(instance.env_file)
    if kept is not None and port is not None and port != kept:
        raise InstanceError(
            f"{instance.env_file} already pins port {kept}; edit it or drop --port."
        )
    chosen = _pick_port({port_of(i) for i in all_instances()}, kept if kept is not None else port)
    Path(instance.data_dir).mkdir(parents=True, exist_ok=True)
    if kept is None:
        with instance.env_file.open("a", encoding="utf-8") as handle:
            handle.write(f"# Instance {name!r}, added by `precursor instance add`.\n")
            handle.write(f"{_PORT_ENV_VAR}={chosen}\n")
    _save([*existing, instance])
    return instance, port_of(instance)


def remove(name: str) -> Instance:
    """Drop ``name`` from the registry (its data directory is left alone)."""
    validate_name(name)
    existing = named()
    instance = next((i for i in existing if i.name == name), None)
    if instance is None:
        raise InstanceError(f"Unknown instance {name!r}.")
    # A foreground `precursor --instance <name>` writes no runtime.json, so the
    # port answering counts as running too.
    if running_url(instance) or port_in_use(port_of(instance)):
        raise InstanceError(
            f"Instance {name!r} is running: stop it first "
            f"(`precursor --instance {name} service stop`)."
        )
    _save([i for i in existing if i.name != name])
    return instance


def _take_flag(args: list[str]) -> tuple[str | None, list[str]]:
    """Pull leading ``--instance NAME`` / ``--instance=NAME`` off ``args``."""
    name: str | None = None
    while args and args[0].startswith("--instance"):
        flag = args.pop(0)
        if flag.startswith("--instance="):
            name = flag.split("=", 1)[1]
        elif flag == "--instance" and args:
            name = args.pop(0)
        else:
            raise InstanceError("--instance needs a name.")
    return name, args


def select(argv: Sequence[str]) -> list[str]:
    """Apply the instance named by ``--instance`` or ``PRECURSOR_INSTANCE``.

    Returns ``argv`` without the flag. Exports the variables the settings read
    (data dir, database, ``.env``), so this must run before anything calls
    :func:`get_settings`; the cache is cleared in case something already did.
    """
    flag, rest = _take_flag(list(argv))
    name = flag or os.environ.get(INSTANCE_ENV_VAR, "").strip() or DEFAULT
    if name == DEFAULT:
        # Inherited from a named instance (a command run from inside one): what it
        # exported points at that instance, not at `default`.
        if os.environ.get(INSTANCE_ENV_VAR, "").strip() not in ("", DEFAULT):
            for key in _EXPORTED:
                os.environ.pop(key, None)
        os.environ.pop(INSTANCE_ENV_VAR, None)
        get_settings.cache_clear()
        return rest
    instance = find(name)
    if instance is None:
        known = ", ".join(i.name for i in all_instances())
        raise InstanceError(f"Unknown instance {name!r}. Known instances: {known}.")
    os.environ.update(
        {
            INSTANCE_ENV_VAR: instance.name,
            _DATA_DIR_ENV_VAR: instance.data_dir,
            ENV_FILE_ENV_VAR: str(instance.env_file),
            "PRECURSOR_INSTANCE_COLOR": instance.color,
        }
    )
    # Only a default: a database set in the instance's own `.env` (PostgreSQL...)
    # wins, and the variable must not stay exported over it.
    if env_file_value(instance.env_file, _DATABASE_ENV_VAR):
        os.environ.pop(_DATABASE_ENV_VAR, None)
    else:
        os.environ[_DATABASE_ENV_VAR] = instance.database_url
    get_settings.cache_clear()
    return rest


def select_or_exit(argv: Sequence[str]) -> list[str]:
    """:func:`select` for ``main()``: a bad name ends the process with its message."""
    try:
        return select(argv)
    except InstanceError as exc:
        raise SystemExit(f"precursor: {exc}") from exc

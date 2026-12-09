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
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass
from pathlib import Path

from precursor.backend.config import Settings, get_settings, is_source_checkout, user_data_dir

DEFAULT = "default"
INSTANCE_ENV_VAR = "PRECURSOR_INSTANCE"
ENV_FILE_ENV_VAR = "PRECURSOR_ENV_FILE"
_PORT_ENV_VAR = "PRECURSOR_PORT"
_REGISTRY_FILENAME = "instances.json"
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
# Taken by the login item of the one tray (autostart.TRAY): an instance of that
# name would share its launchd label, systemd unit and Run value.
_RESERVED = frozenset({"tray"})
# What `select` exports for a named instance.
EXPORTED_VARS = (
    INSTANCE_ENV_VAR,
    "PRECURSOR_DATA_DIR",
    "PRECURSOR_DATABASE_URL",
    ENV_FILE_ENV_VAR,
    "PRECURSOR_INSTANCE_COLOR",
)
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

    def settings(self) -> Settings:
        """This instance's settings, whichever instance the calling process is.

        What lets one process (``service … --all``, the tray) drive several
        instances: each call reads the instance's own ``.env``, and the
        explicit values win over whatever this process exported for itself.
        """
        if self.name != DEFAULT:
            return Settings(
                _env_file=self.env_file,
                data_dir=self.data_dir,
                database_url=self.database_url,
                instance=self.name,
                instance_color=self.color,
            )
        with _default_environ():
            return Settings(_env_file=_default_env_file())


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


@contextlib.contextmanager
def _default_environ() -> Iterator[None]:
    """The environment as the ``default`` instance sees it.

    A process that selected a named instance exported that instance's data
    directory and database; ``default`` must not read them. Only that case
    touches ``os.environ`` (briefly, while settings are built): otherwise the
    variables are the default instance's own.
    """
    if not os.environ.get(INSTANCE_ENV_VAR):
        yield
        return
    saved = {key: os.environ.pop(key) for key in EXPORTED_VARS if key in os.environ}
    try:
        yield
    finally:
        os.environ.update(saved)


def validate_name(name: str) -> str:
    if name == DEFAULT:
        raise InstanceError(f"'{DEFAULT}' is the built-in instance and can't be added or removed.")
    if name in _RESERVED:
        raise InstanceError(f"{name!r} is reserved; choose another name.")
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


def default_instance() -> Instance:
    return Instance(name=DEFAULT, data_dir=str(root()))


def all_instances() -> list[Instance]:
    return [default_instance(), *named()]


def find(name: str) -> Instance | None:
    if name == DEFAULT:
        return default_instance()
    return next((i for i in named() if i.name == name), None)


def env_file_port(path: Path) -> int | None:
    """The port assigned by an uncommented ``PRECURSOR_PORT`` line, if any."""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return None
    for line in lines:
        key, sep, value = line.strip().partition("=")
        if sep and key.strip().upper() == _PORT_ENV_VAR:
            try:
                return int(value.strip().strip("\"'"))
            except ValueError:
                return None
    return None


def port_of(instance: Instance) -> int:
    env_file = _default_env_file() if instance.name == DEFAULT else instance.env_file
    port = env_file_port(env_file)
    if port is not None:
        return port
    default: int = type(get_settings()).model_fields["port"].default
    return default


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
    from precursor.backend.__main__ import _port_free

    if requested is not None:
        if requested in taken:
            raise InstanceError(f"Port {requested} is already used by another instance.")
        if not _port_free("127.0.0.1", requested):
            raise InstanceError(f"Port {requested} is in use on this machine.")
        return requested
    start = max(taken) + 1
    for port in range(start, start + _PORT_SCAN):
        if port not in taken and _port_free("127.0.0.1", port):
            return port
    raise InstanceError(f"No free port in {start}-{start + _PORT_SCAN - 1}; pass --port.")


def add(name: str, *, port: int | None = None, color: str = "") -> tuple[Instance, int]:
    """Register ``name`` with its own data directory and a port no other instance uses."""
    validate_name(name)
    existing = named()
    if any(i.name == name for i in existing):
        raise InstanceError(f"Instance {name!r} already exists.")
    chosen = _pick_port({port_of(i) for i in all_instances()}, port)
    instance = Instance(name=name, data_dir=str(root() / "instances" / name), color=color)
    Path(instance.data_dir).mkdir(parents=True, exist_ok=True)
    if env_file_port(instance.env_file) is None:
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
    if running_url(instance):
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
        os.environ.pop(INSTANCE_ENV_VAR, None)
        return rest
    instance = find(name)
    if instance is None:
        known = ", ".join(i.name for i in all_instances())
        raise InstanceError(f"Unknown instance {name!r}. Known instances: {known}.")
    os.environ.update(
        {
            INSTANCE_ENV_VAR: instance.name,
            "PRECURSOR_DATA_DIR": instance.data_dir,
            "PRECURSOR_DATABASE_URL": instance.database_url,
            ENV_FILE_ENV_VAR: str(instance.env_file),
            "PRECURSOR_INSTANCE_COLOR": instance.color,
        }
    )
    get_settings.cache_clear()
    return rest


def select_or_exit(argv: Sequence[str]) -> list[str]:
    """:func:`select` for ``main()``: a bad name ends the process with its message."""
    try:
        return select(argv)
    except InstanceError as exc:
        raise SystemExit(f"precursor: {exc}") from exc

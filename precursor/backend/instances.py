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
import shutil
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import IO, Any

from dotenv import dotenv_values
from pydantic import ValidationError

from precursor.backend import file_lock, scoped_settings
from precursor.backend.config import Settings, get_settings, is_source_checkout, user_data_dir
from precursor.backend.instance_colors import NAMED_COLORS as NAMED_COLORS
from precursor.backend.instance_colors import hex_of
from precursor.backend.instance_colors import valid_color as valid_color

DEFAULT = "default"
INSTANCE_ENV_VAR = "PRECURSOR_INSTANCE"
ENV_FILE_ENV_VAR = "PRECURSOR_ENV_FILE"
_PORT_ENV_VAR = "PRECURSOR_PORT"
_DATA_DIR_ENV_VAR = "PRECURSOR_DATA_DIR"
_DATABASE_ENV_VAR = "PRECURSOR_DATABASE_URL"
# What `select` exports for a named instance, and clears again for `default`.
EXPORTED_VARS = (
    INSTANCE_ENV_VAR,
    _DATA_DIR_ENV_VAR,
    _DATABASE_ENV_VAR,
    ENV_FILE_ENV_VAR,
    "PRECURSOR_INSTANCE_COLOR",
)
_MAX_PORT = 65535
_REGISTRY_FILENAME = "instances.json"
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
# Taken by the login item of the one tray (autostart.TRAY): an instance of that
# name would share its launchd label, systemd unit and Run value.
_RESERVED = frozenset({"tray"})
# How far `add` scans for a free port above the highest one already taken.
_PORT_SCAN = 100


class InstanceError(ValueError):
    """An instance name or port that can't be used."""


@dataclass(frozen=True)
class Instance:
    name: str
    data_dir: str
    color: str = ""
    # Only `default` has one: the name shown for it (`default` stays its name).
    label: str = ""

    @property
    def shown_name(self) -> str:
        return self.label or self.name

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
        A database set in the instance's ``.env`` wins, as in :func:`select`.
        So does its port, unless this process *is* the instance: a
        ``PRECURSOR_PORT`` in the caller's environment is the caller's own.

        Raises :class:`InstanceError` for a value its ``.env`` gets wrong, so
        one broken instance fails alone in ``--all`` instead of crashing it.
        """
        try:
            return self._settings()
        except ValidationError as exc:
            raise InstanceError(f"{self.name}: invalid settings ({_first_error(exc)})") from exc
        except UnicodeDecodeError as exc:
            raise InstanceError(f"{self.name}: {env_file_of(self)} is not UTF-8 text") from exc

    def stop_settings(self) -> Settings:
        """Settings enough to find and stop this instance, valid ``.env`` or not.

        Stopping needs only what the registry knows (its name, for the login
        item, and its data directory, for ``runtime.json``). So a ``.env`` that
        broke while the instance ran must not leave it unstoppable: fall back
        to those two values, unvalidated.
        """
        try:
            return self.settings()
        except (InstanceError, OSError):
            return Settings.model_construct(data_dir=self.data_dir, instance=self.name)

    def _settings(self) -> Settings:
        if self.name != DEFAULT:
            own = os.environ.get(INSTANCE_ENV_VAR, "").strip() == self.name
            port: dict[str, Any] = {} if own else {"port": port_of(self)}
            return Settings(
                _env_file=self.env_file,
                data_dir=self.data_dir,
                database_url=env_file_value(self.env_file, _DATABASE_ENV_VAR) or self.database_url,
                instance=self.name,
                instance_color=self.color,
                **port,
            )
        env_file = _runtime_env_file(self)
        if not os.environ.get(INSTANCE_ENV_VAR):
            return Settings(_env_file=env_file, data_dir=self.data_dir)
        # This process runs as a named instance: what it exported for itself
        # (location, and the port it bound) is not `default`'s, in its
        # environment or in its `.env`'s ${VAR} references.
        environ = {k: v for k, v in os.environ.items() if k not in _LIFTED_VARS}
        return scoped_settings.settings_in(environ, _env_file=env_file, data_dir=self.data_dir)


def _first_error(exc: ValidationError) -> str:
    error = exc.errors()[0]
    field = ".".join(str(part) for part in error["loc"]) or "?"
    return f"{field}: {error['msg']}"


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


# What a process running as a named instance exports for itself, which
# `default` must not read: `select`'s variables and the port it bound.
_LIFTED_VARS = frozenset((*EXPORTED_VARS, _PORT_ENV_VAR))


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


def parse_color(value: str) -> str:
    """A hex colour from ``#rgb`` / ``#rrggbb`` or a name in :data:`NAMED_COLORS`."""
    color = hex_of(value)
    if color:
        return color
    names = ", ".join(NAMED_COLORS)
    raise InstanceError(f"Invalid colour {value!r}: use a hex colour such as #2f81f7, or {names}.")


def named() -> list[Instance]:
    """The registered named instances (not ``default``), in registry order."""
    out: list[Instance] = []
    for item in _read_registry().get("instances") or []:
        with contextlib.suppress(KeyError, TypeError):
            out.append(
                Instance(
                    name=str(item["name"]),
                    data_dir=str(item["data_dir"]),
                    color=str(item.get("color") or ""),
                )
            )
    return out


def _read_registry() -> dict[str, Any]:
    try:
        raw = json.loads(_registry_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


@contextlib.contextmanager
def registry_lock() -> Iterator[None]:
    """Serialise read-check-write of the registry across processes.

    Two `instance add` at once would otherwise read the same list, pick the same
    port and each save over the other.
    """
    with file_lock.held(root() / "instances.lock"):
        yield


# The serving process holds this lock in its data directory for its lifetime
# (`claim_data_dir`, from the app lifespan): whatever port or host it bound, and
# whether or not it wrote runtime.json, the lock says the directory is in use.
_IN_USE_FILENAME = "in-use.lock"
_claimed: dict[str, IO[bytes]] = {}


class DataDirInUseError(RuntimeError):
    """Another live process already serves this data directory."""


def _try_claim(path: Path) -> IO[bytes] | None:
    """The locked claim file, or ``None`` when another holder has it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+b")
    if file_lock.lock(handle, blocking=False):
        return handle
    handle.close()
    return None


def claim_data_dir(data_dir: str) -> None:
    """Mark ``data_dir`` as in use by this process until it exits.

    Raises :class:`DataDirInUseError` when another process holds it (a second
    server on the same data would be invisible to ``remove`` once the first
    exits, and two writers share one database), or when the selected named
    instance was removed meanwhile (``remove`` deregisters before releasing the
    claim, so this check after taking it can't miss that).
    """
    path = Path(data_dir).resolve() / _IN_USE_FILENAME
    if str(path) in _claimed:
        return
    try:
        handle = _try_claim(path)
    except OSError as exc:
        # Starting unclaimed would let a second server onto the same data.
        raise DataDirInUseError(
            f"Could not lock {path} ({exc}). Make the data directory writable "
            "(or remove whatever is in that file's place) and start again."
        ) from exc
    if handle is None:
        raise DataDirInUseError(
            f"Another Precursor is using {path.parent} (running, or being removed). "
            "Stop it first (`precursor service stop`, or Ctrl-C in its terminal)."
        )
    name = os.environ.get(INSTANCE_ENV_VAR, "").strip()
    current = find(name) if name and name != DEFAULT else None
    if (
        name
        and name != DEFAULT
        and (current is None or Path(current.data_dir).resolve() != path.parent)
    ):
        file_lock.unlock(handle)
        handle.close()
        raise DataDirInUseError(f"Instance {name!r} is no longer registered.")
    _claimed[str(path)] = handle


@contextlib.contextmanager
def exclusive_data_dir(data_dir: str) -> Iterator[None]:
    """Hold ``data_dir``'s claim for the block (a restore), so no server starts in it.

    Raises :class:`DataDirInUseError` when a live process already holds it.
    """
    path = Path(data_dir).resolve() / _IN_USE_FILENAME
    with file_lock.held(path, blocking=False) as got:
        if not got:
            raise DataDirInUseError(f"Another Precursor is using {path.parent} (running).")
        yield


def data_dir_in_use(data_dir: str) -> bool:
    """Whether a live process (this one included) holds ``data_dir``'s claim."""
    path = Path(data_dir).resolve() / _IN_USE_FILENAME
    if str(path) in _claimed:
        return True
    try:
        with path.open("rb") as handle:
            if not file_lock.lock(handle, blocking=False):
                return True
            file_lock.unlock(handle)
    except OSError:
        return False
    return False


def _save(items: Sequence[Instance], default: Instance | None = None) -> None:
    """Write the named instances, and ``default``'s look (else keep the saved one)."""
    entries = [{k: v for k, v in asdict(i).items() if k != "label"} for i in items]
    raw: dict[str, Any] = {"instances": entries}
    look = {"label": default.label, "color": default.color} if default else _default_look()
    if any(look.values()):
        raw["default"] = look
    path = _registry_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(raw, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def save_default(instance: Instance) -> None:
    """Keep ``default``'s label and colour (under :func:`registry_lock`)."""
    _save(named(), default=instance)


def _default_look() -> dict[str, str]:
    """``default``'s label and colour in the registry: anyone can edit it, so a
    label ``set_label`` would refuse (reserved, another instance's name) is dropped."""
    look = _read_registry().get("default")
    look = look if isinstance(look, dict) else {}
    label = str(look.get("label") or "")
    taken = {DEFAULT, *_RESERVED, *(i.name for i in named())}
    return {
        "label": label if _NAME_RE.match(label) and label not in taken else "",
        "color": valid_color(str(look.get("color") or "")),
    }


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


def _runtime_env_file(instance: Instance) -> Path:
    """The ``.env`` the supervised ``default`` reads: the one in its working
    directory, which for an installed wheel is its data directory, wherever
    ``PRECURSOR_DATA_DIR`` moved it (the repository root in a checkout)."""
    if is_source_checkout():
        return _default_env_file()
    return Path(instance.data_dir) / ".env"


def env_file_of(instance: Instance) -> Path:
    """The ``.env`` ``instance`` actually reads (``default``'s may be elsewhere)."""
    return instance.env_file if instance.name != DEFAULT else _runtime_env_file(instance)


def default_instance() -> Instance:
    configured = _default_setting(_DATA_DIR_ENV_VAR)
    # Relative paths resolve where the supervisor runs `default` (see _default_env_file).
    data_dir = (_default_env_file().parent / configured).resolve() if configured else root()
    return Instance(name=DEFAULT, data_dir=str(data_dir), **_default_look())


def all_instances() -> list[Instance]:
    return [default_instance(), *named()]


def find(name: str) -> Instance | None:
    if name == DEFAULT:
        return default_instance()
    return next((i for i in named() if i.name == name), None)


def env_file_value(path: Path, name: str, *, keep_empty: bool = False) -> str | None:
    """``name``'s value in a ``.env``, parsed as the settings parse it.

    Same parser as pydantic-settings (python-dotenv: ``export``, quotes, inline
    comments, last assignment wins) and case-insensitive like ``Settings``.
    An empty value reads as unset, unless ``keep_empty`` (where ``""`` means
    something, like ``PRECURSOR_UPDATE_CHANNEL=``).
    """
    if not path.is_file():
        return None
    try:
        values = dotenv_values(path, encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    found = None
    for key, value in values.items():
        if key.upper() == name and (value or (keep_empty and value is not None)):
            found = value.strip()
    return found if keep_empty else (found or None)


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
        port = _as_port(_default_port_setting(instance))
    else:
        port = env_file_port(instance.env_file)
    if port is not None:
        return port
    default: int = type(get_settings()).model_fields["port"].default
    return default


def _default_port_setting(instance: Instance) -> str | None:
    """``default``'s port, from the ``.env`` it actually reads (see
    :meth:`Instance.settings`), unless this process is ``default`` and its
    environment sets one."""
    if not os.environ.get(INSTANCE_ENV_VAR, "").strip():
        value = os.environ.get(_PORT_ENV_VAR, "").strip()
        if value:
            return value
    return env_file_value(_runtime_env_file(instance), _PORT_ENV_VAR)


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


def state_of(instance: Instance) -> tuple[str, str | None]:
    """``("running", url)``, ``("listening", url)`` or ``("stopped", None)``.

    *running* without a URL: a process holds the data directory's claim but
    recorded no ``runtime.json`` (a foreground ``precursor --instance <name>``).
    *listening*: no claim, but the instance's port answers. Both count as
    running wherever being wrong would cost data.
    """
    url = running_url(instance)
    if url or data_dir_in_use(instance.data_dir):
        return "running", url
    port = port_of(instance)
    if port_in_use(port):
        return "listening", f"http://127.0.0.1:{port}/"
    return "stopped", None


def suggest_port() -> int:
    """The port ``add`` would pick now, or 0 when none is free in its range."""
    try:
        return _pick_port({port_of(i) for i in all_instances()}, None)
    except InstanceError:
        return 0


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
    color = parse_color(color) if color else ""
    with registry_lock():
        return _add(name, port, color)


def set_color(name: str, color: str) -> Instance:
    """Give ``name`` another colour (empty: back to the one derived from its name,
    or to the plain logo for ``default``).

    Read live by the app (``/api/version``), so an open window shows it on its
    next load, without a restart.
    """
    color = parse_color(color) if color else ""
    with registry_lock():
        if name == DEFAULT:
            updated = replace(default_instance(), color=color)
            save_default(updated)
            return updated
        existing = named()
        instance = next((i for i in existing if i.name == name), None)
        if instance is None:
            raise InstanceError(f"Unknown instance {name!r}.")
        updated = replace(instance, color=color)
        _save([updated if i.name == name else i for i in existing])
        return updated


def _refuse_taken(name: str, existing: Sequence[Instance]) -> None:
    # The name shown for `default` too: two rows of one name could not be told apart.
    if any(i.name == name for i in existing) or name == _default_look()["label"]:
        raise InstanceError(f"Instance {name!r} already exists.")


def _add(name: str, port: int | None, color: str) -> tuple[Instance, int]:
    existing = named()
    _refuse_taken(name, existing)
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
        # A kept `.env` may not end with a newline: don't glue onto its last line.
        try:
            unterminated = not instance.env_file.read_bytes().endswith(b"\n")
        except FileNotFoundError:
            unterminated = False
        with instance.env_file.open("a", encoding="utf-8") as handle:
            if unterminated and instance.env_file.stat().st_size:
                handle.write("\n")
            handle.write(f"# Instance {name!r}, added by `precursor instance add`.\n")
            handle.write(f"{_PORT_ENV_VAR}={chosen}\n")
    _save([*existing, instance])
    return instance, port_of(instance)


def remove(name: str, *, delete_data: bool = False) -> tuple[Instance, bool]:
    """Drop ``name`` from the registry; with ``delete_data``, its directory too.

    Returns the instance and whether its data was deleted: only a directory
    ``add`` created is, never one somebody pointed the registry at.

    Holds the registry lock (no concurrent ``add`` re-registers the directory)
    and the data directory's own claim (no server starts on it) from the
    liveness check to the deletion. A server that tries to start meanwhile fails
    its claim, and one that gets it afterwards finds the instance unregistered
    (see :func:`claim_data_dir`).
    """
    validate_name(name)
    with registry_lock():
        existing = named()
        instance = next((i for i in existing if i.name == name), None)
        if instance is None:
            raise InstanceError(f"Unknown instance {name!r}.")
        data_dir = Path(instance.data_dir)
        claim = _try_claim(data_dir / _IN_USE_FILENAME)
        try:
            _refuse_busy(instance, claim)
            _save([i for i in existing if i.name != name])
            if not delete_data or not _owned_by_registry(name, data_dir):
                return instance, False
            try:
                _delete_contents(data_dir, keep=_IN_USE_FILENAME)
            except OSError as exc:
                raise InstanceError(
                    f"Instance {name!r} was removed, but {data_dir} could not be fully "
                    f"deleted: {exc}"
                ) from exc
        finally:
            if claim is not None:
                file_lock.unlock(claim)
                claim.close()
        # The claim file last, once released (Windows can't delete an open file).
        with contextlib.suppress(OSError):
            (data_dir / _IN_USE_FILENAME).unlink()
            data_dir.rmdir()
        return instance, True


def _refuse_busy(instance: Instance, claim: IO[bytes] | None) -> None:
    """Refuse to remove or rename an instance that runs or has a login item.

    ``claim`` is the data directory's claim, ``None`` when somebody else holds it.
    """
    name = instance.name
    if claim is None or running_url(instance) or port_in_use(port_of(instance)):
        raise InstanceError(
            f"Instance {name!r} is running: stop it first "
            f"(`precursor --instance {name} service stop`)."
        )
    if _has_login_item(name):
        # Left behind, it would start an unknown instance at every login, and
        # `--instance <name> service uninstall` could no longer reach it.
        raise InstanceError(
            f"Instance {name!r} has a login item: remove it first "
            f"(`precursor --instance {name} service uninstall`)."
        )


def rename(old: str, new: str) -> Instance:
    """Give the stopped named instance ``old`` the name ``new``; its colour stays.

    The directory ``add`` made for it moves to ``instances/<new>``; one somebody
    pointed the registry at keeps its path. The registry names the new path
    before the claim is released (a server starting for ``old`` meanwhile finds
    it unregistered, see :func:`claim_data_dir`), and the move happens after
    (Windows can't move a directory holding an open file). A failed move puts
    the registry back.
    """
    if old == DEFAULT:
        raise InstanceError(f"'{DEFAULT}' keeps its name: give it a label to show instead.")
    validate_name(new)
    with registry_lock():
        existing = named()
        instance = next((i for i in existing if i.name == old), None)
        if instance is None:
            raise InstanceError(f"Unknown instance {old!r}.")
        _refuse_taken(new, existing)
        source = Path(instance.data_dir)
        renamed = replace(instance, name=new)
        claim = _try_claim(source / _IN_USE_FILENAME)
        try:
            _refuse_busy(instance, claim)
            if _owned_by_registry(old, source):
                target = root() / "instances" / new
                if target.exists() or target.is_symlink():
                    raise InstanceError(
                        f"{target} already exists: move it away or pick another name."
                    )
                _refuse_paths_into(instance, source)
                renamed = replace(renamed, data_dir=str(target))
            _save([renamed if i.name == old else i for i in existing])
        finally:
            if claim is not None:
                file_lock.unlock(claim)
                claim.close()
        if renamed.data_dir != instance.data_dir:
            try:
                source.rename(renamed.data_dir)
            except OSError as exc:
                _save(existing)
                raise InstanceError(
                    f"Could not move {source} to {renamed.data_dir}: {exc}"
                ) from exc
        return renamed


def _refuse_paths_into(instance: Instance, directory: Path) -> None:
    """Refuse to move ``directory`` while ``instance``'s ``.env`` names a path in it.

    A setting such as ``PRECURSOR_DATABASE_URL`` written out in full would go
    on pointing at the old place, where nothing is left after the move.
    """
    try:
        text = env_file_of(instance).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    if any(str(form) in text for form in {directory, directory.resolve()}):
        raise InstanceError(
            f"{env_file_of(instance)} names a path inside {directory}, which would point "
            "at the old place after the rename: change or remove that setting first."
        )


def owns_data(instance: Instance) -> bool:
    """Whether ``remove(..., delete_data=True)`` would really delete its directory."""
    return instance.name != DEFAULT and _owned_by_registry(instance.name, Path(instance.data_dir))


def _owned_by_registry(name: str, data_dir: Path) -> bool:
    """Whether ``data_dir`` is the real directory ``add`` made for ``name``.

    Not a path somebody pointed the registry at, and not a symlink: deleting
    through one would reach whatever it targets.
    """
    expected = root() / "instances" / name
    if data_dir != expected or expected.is_symlink() or not expected.is_dir():
        return False
    return expected.resolve().parent == (root() / "instances").resolve()


def _delete_contents(directory: Path, *, keep: str) -> None:
    for child in directory.iterdir():
        if child.name == keep:
            continue
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()


def _has_login_item(name: str) -> bool:
    from precursor.backend import autostart

    return autostart.info(autostart.app_unit(name)).installed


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
    inherited = os.environ.get(INSTANCE_ENV_VAR, "").strip() or DEFAULT
    name = flag or inherited
    if name != inherited:
        # A running instance exports the port it bound (`_run_prod`), and its
        # command runner's shells inherit it. Kept, it would beat the target's
        # own `.env`; a child of the same instance keeps it. Use --port instead.
        os.environ.pop(_PORT_ENV_VAR, None)
    if name == DEFAULT:
        # Inherited from a named instance (a command run from inside one): what it
        # exported points at that instance, not at `default`.
        if os.environ.get(INSTANCE_ENV_VAR, "").strip() not in ("", DEFAULT):
            for key in EXPORTED_VARS:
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

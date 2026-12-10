"""Named instances: registry, selection before settings load, the CLI (#569)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from precursor.backend import __main__ as entry
from precursor.backend import config, instance_cli, instances, supervisor
from tests.support import isolate_instances

_EXPORTED = (
    "PRECURSOR_INSTANCE",
    "PRECURSOR_DATA_DIR",
    "PRECURSOR_DATABASE_URL",
    "PRECURSOR_ENV_FILE",
    "PRECURSOR_INSTANCE_COLOR",
    "PRECURSOR_PORT",
)


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    yield isolate_instances(monkeypatch, tmp_path)
    config.get_settings.cache_clear()


def test_only_default_without_a_registry(_isolated: Path) -> None:
    assert [i.name for i in instances.all_instances()] == ["default"]
    assert instances.find("default").data_dir == str(_isolated)  # type: ignore[union-attr]


def test_add_creates_a_directory_and_pins_a_port_nobody_else_uses(_isolated: Path) -> None:
    work, work_port = instances.add("work")
    _, personal_port = instances.add("personal", color="#2f81f7")

    assert work_port == 8001  # the default instance keeps 8000
    assert personal_port == 8002
    assert Path(work.data_dir) == _isolated / "instances" / "work"
    assert instances.env_file_port(work.env_file) == 8001
    assert [i.name for i in instances.all_instances()] == ["default", "work", "personal"]
    assert instances.find("personal").color == "#2f81f7"  # type: ignore[union-attr]


def test_add_honours_the_default_instances_pinned_port(_isolated: Path) -> None:
    # A checkout's default `.env` sits at the repo root, i.e. the root's parent.
    (_isolated.parent / ".env").write_text("PRECURSOR_PORT=8500\n", encoding="utf-8")
    _, port = instances.add("work")
    assert port == 8501


def test_add_refuses_a_port_another_instance_holds(_isolated: Path) -> None:
    instances.add("work", port=9000)
    with pytest.raises(instances.InstanceError, match="another instance"):
        instances.add("personal", port=9000)
    with pytest.raises(instances.InstanceError, match="another instance"):
        instances.add("other", port=8000)


def test_add_refuses_a_busy_port(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(entry, "_port_free", lambda _host, _port: False)
    with pytest.raises(instances.InstanceError, match="in use"):
        instances.add("work", port=9000)


@pytest.mark.parametrize("name", ["default", "Work", "-x", "a b", "x" * 33, ""])
def test_invalid_names_are_refused(name: str) -> None:
    with pytest.raises(instances.InstanceError):
        instances.add(name)


def test_duplicate_names_are_refused() -> None:
    instances.add("work")
    with pytest.raises(instances.InstanceError, match="already exists"):
        instances.add("work")


def test_a_corrupt_registry_reads_as_empty(_isolated: Path) -> None:
    (_isolated / "instances.json").write_text("{not json", encoding="utf-8")
    assert instances.named() == []


def test_select_exports_the_instance_before_settings_load(_isolated: Path) -> None:
    work, _ = instances.add("work", color="#123456")
    config.get_settings()  # cached with the default values first

    rest = instances.select(["--instance", "work", "service", "status"])

    assert rest == ["service", "status"]
    settings = config.get_settings()
    assert settings.instance == "work"
    assert settings.instance_color == "#123456"
    assert settings.data_dir == work.data_dir
    assert settings.port == 8001  # read from the instance's own .env
    assert settings.database_url.endswith(f"{Path(work.data_dir).as_posix()}/precursor.db")


def test_select_accepts_the_equals_form_and_the_env_var(monkeypatch: pytest.MonkeyPatch) -> None:
    instances.add("work")
    assert instances.select(["--instance=work"]) == []
    assert os.environ["PRECURSOR_INSTANCE"] == "work"

    monkeypatch.setenv("PRECURSOR_INSTANCE", "work")
    monkeypatch.delenv("PRECURSOR_DATA_DIR")
    assert instances.select(["service", "status"]) == ["service", "status"]
    assert config.get_settings().instance == "work"


def test_select_default_changes_nothing() -> None:
    assert instances.select(["--dev"]) == ["--dev"]
    assert "PRECURSOR_DATA_DIR" not in os.environ
    assert config.get_settings().instance == "default"


def test_select_unknown_name_lists_the_known_ones() -> None:
    instances.add("work")
    with pytest.raises(instances.InstanceError, match="Known instances: default, work"):
        instances.select(["--instance", "nope"])
    with pytest.raises(instances.InstanceError, match="needs a name"):
        instances.select(["--instance"])


def test_flag_after_the_subcommand_is_left_to_it() -> None:
    assert instances.select(["service", "--instance", "x"]) == ["service", "--instance", "x"]


def test_supervisor_reads_the_selected_instances_env_file() -> None:
    work, _ = instances.add("work")
    instances.select(["--instance", "work"])
    assert supervisor.port_is_pinned() is True
    assert supervisor.instance_settings().port == 8001
    assert supervisor.working_dir() is not None
    assert Path(os.environ["PRECURSOR_ENV_FILE"]) == work.env_file


def test_remove_keeps_data_unless_asked(_isolated: Path, capsys: pytest.CaptureFixture) -> None:
    work, _ = instances.add("work")
    assert instance_cli.main(["remove", "work"]) == 0
    assert Path(work.data_dir).is_dir()
    assert instances.find("work") is None

    personal, _ = instances.add("personal")
    assert instance_cli.main(["remove", "personal", "--delete-data"]) == 0
    assert not Path(personal.data_dir).exists()


def test_remove_refuses_a_running_instance(monkeypatch: pytest.MonkeyPatch) -> None:
    work, _ = instances.add("work")
    Path(work.data_dir, "runtime.json").write_text(
        json.dumps({"pid": os.getpid(), "url": "http://127.0.0.1:8001/"}), encoding="utf-8"
    )
    with pytest.raises(instances.InstanceError, match="is running"):
        instances.remove("work")
    with pytest.raises(instances.InstanceError):
        instances.remove("default")


def test_cli_add_and_list(capsys: pytest.CaptureFixture) -> None:
    assert instance_cli.main(["add", "work", "--port", "9100"]) == 0
    assert "port 9100" in capsys.readouterr().out

    assert instance_cli.main(["list", "--json"]) == 0
    rows = json.loads(capsys.readouterr().out)
    assert [(r["name"], r["port"], r["running"]) for r in rows] == [
        ("default", 8000, False),
        ("work", 9100, False),
    ]

    assert instance_cli.main(["list"]) == 0
    assert "work" in capsys.readouterr().out
    assert instance_cli.main(["add", "work"]) == 1


def test_main_dispatches_the_instance_subcommand(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    monkeypatch.setattr("sys.argv", ["precursor", "instance", "list"])
    with pytest.raises(SystemExit) as exit_info:
        entry.main()
    assert exit_info.value.code == 0
    assert "default" in capsys.readouterr().out

    monkeypatch.setattr("sys.argv", ["precursor", "--instance", "nope", "service", "status"])
    with pytest.raises(SystemExit, match="Unknown instance 'nope'"):
        entry.main()


def test_remove_refuses_an_instance_whose_port_answers(monkeypatch: pytest.MonkeyPatch) -> None:
    # A foreground `precursor --instance work` writes no runtime.json.
    instances.add("work")
    monkeypatch.setattr(entry, "_port_free", lambda _host, _port: False)
    with pytest.raises(instances.InstanceError, match="is running"):
        instances.remove("work")
    assert instances.find("work") is not None


def test_selecting_default_drops_what_a_named_instance_exported() -> None:
    instances.add("work")
    instances.select(["--instance", "work"])
    assert config.get_settings().instance == "work"

    # A command run from inside `work` inherits its variables.
    assert instances.select(["--instance", "default"]) == []
    for key in _EXPORTED[:-1]:
        assert key not in os.environ
    assert config.get_settings().instance == "default"


def test_select_default_keeps_the_users_own_overrides(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    monkeypatch.setenv("PRECURSOR_DATA_DIR", str(tmp_path / "mine"))
    instances.select([])
    assert os.environ["PRECURSOR_DATA_DIR"] == str(tmp_path / "mine")


def test_a_database_in_the_instance_env_file_wins() -> None:
    work, _ = instances.add("work")
    with work.env_file.open("a", encoding="utf-8") as handle:
        handle.write("PRECURSOR_DATABASE_URL=postgresql+asyncpg://u:p@localhost/work\n")
    instances.select(["--instance", "work"])
    assert "PRECURSOR_DATABASE_URL" not in os.environ
    assert config.get_settings().database_url == "postgresql+asyncpg://u:p@localhost/work"


def test_default_follows_its_own_overrides(
    monkeypatch: pytest.MonkeyPatch, _isolated: Path, tmp_path: Path
) -> None:
    monkeypatch.setenv("PRECURSOR_DATA_DIR", str(tmp_path / "elsewhere"))
    monkeypatch.setenv("PRECURSOR_PORT", "8300")
    default = instances.default_instance()
    assert default.data_dir == str(tmp_path / "elsewhere")
    assert instances.port_of(default) == 8300
    _, port = instances.add("work")
    assert port == 8301

    # Inside a named instance, those variables are the named one's.
    instances.select(["--instance", "work"])
    assert instances.default_instance().data_dir == str(_isolated)


@pytest.mark.parametrize("port", [0, -1, 65536, 10**9])
def test_out_of_range_ports_are_refused(port: int) -> None:
    with pytest.raises(instances.InstanceError, match="out of range"):
        instances.add("work", port=port)


def test_the_automatic_scan_stops_at_the_last_port() -> None:
    instances.add("top", port=65535)
    with pytest.raises(instances.InstanceError, match="pass --port"):
        instances.add("work")


def test_re_adding_a_kept_directory_checks_its_port(_isolated: Path) -> None:
    work, _ = instances.add("work", port=9000)
    instances.remove("work")
    instances.add("personal", port=9001)

    with pytest.raises(instances.InstanceError, match="already pins port 9000"):
        instances.add("work", port=9002)
    _, port = instances.add("work")
    assert port == 9000

    instances.remove("work")
    work.env_file.write_text("PRECURSOR_PORT=9001\n", encoding="utf-8")
    with pytest.raises(instances.InstanceError, match="another instance"):
        instances.add("work")


def test_a_failed_delete_is_reported(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    instances.add("work")

    def _fail(_path: object) -> None:
        raise PermissionError("locked")

    monkeypatch.setattr(instances, "_delete_contents", lambda _dir, keep: _fail(_dir))
    assert instance_cli.main(["remove", "work", "--delete-data"]) == 1
    assert "could not be fully deleted" in capsys.readouterr().err


def test_env_file_lookups_parse_like_the_settings(_isolated: Path) -> None:
    work, _ = instances.add("work")
    work.env_file.write_text(
        "PRECURSOR_PORT=9000\n"
        "export PRECURSOR_DATABASE_URL='postgresql+asyncpg://u:p@localhost/work'  # work db\n"
        "precursor_port=9100\n",
        encoding="utf-8",
    )
    assert instances.port_of(work) == 9100  # last assignment wins, any case
    instances.select(["--instance", "work"])
    assert "PRECURSOR_DATABASE_URL" not in os.environ
    assert config.get_settings().database_url == "postgresql+asyncpg://u:p@localhost/work"
    assert config.get_settings().port == 9100


def test_concurrent_adds_never_share_a_port_or_lose_one() -> None:
    import threading

    names = [f"i{n}" for n in range(6)]
    threads = [threading.Thread(target=instances.add, args=(n,)) for n in names]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    registered = instances.named()
    assert sorted(i.name for i in registered) == sorted(names)
    ports = [instances.port_of(i) for i in registered]
    assert len(set(ports)) == len(ports)


def test_switching_instance_drops_the_inherited_port(monkeypatch: pytest.MonkeyPatch) -> None:
    instances.add("work")
    _, personal_port = instances.add("personal")
    # A shell started by `work`'s command runner.
    monkeypatch.setenv("PRECURSOR_INSTANCE", "work")
    monkeypatch.setenv("PRECURSOR_PORT", "8001")

    instances.select(["--instance", "personal"])
    assert "PRECURSOR_PORT" not in os.environ
    assert config.get_settings().port == personal_port


def test_a_child_of_the_same_instance_keeps_its_port(monkeypatch: pytest.MonkeyPatch) -> None:
    instances.add("work")
    monkeypatch.setenv("PRECURSOR_INSTANCE", "work")
    monkeypatch.setenv("PRECURSOR_PORT", "8123")
    instances.select([])
    assert os.environ["PRECURSOR_PORT"] == "8123"


def test_list_shows_a_foreground_instance_as_listening(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture
) -> None:
    instances.add("work")
    monkeypatch.setattr(entry, "_port_free", lambda _host, port: port != 8001)
    assert instance_cli.main(["list", "--json"]) == 0
    rows = {r["name"]: r for r in json.loads(capsys.readouterr().out)}
    assert rows["work"]["state"] == "listening"
    assert rows["work"]["running"] is True
    assert rows["work"]["url"] == "http://127.0.0.1:8001/"
    assert rows["default"]["state"] == "stopped"


@pytest.mark.skipif(os.name == "nt", reason="flock probe")
def test_data_is_deleted_under_both_locks(monkeypatch: pytest.MonkeyPatch, _isolated: Path) -> None:
    import fcntl

    instances.add("work")
    seen: list[tuple[bool, bool]] = []

    def _held(path: Path) -> bool:
        with path.open("a+b") as handle:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return True
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            return False

    def _probe(directory: Path, keep: str) -> None:
        seen.append((_held(_isolated / "instances.lock"), _held(directory / "in-use.lock")))

    monkeypatch.setattr(instances, "_delete_contents", _probe)
    assert instances.remove("work", delete_data=True)[1] is True
    assert seen == [(True, True)]


def test_a_live_process_on_any_port_blocks_removal(capsys: pytest.CaptureFixture) -> None:
    """A foreground run on another port or host still holds its data dir's claim."""
    import subprocess
    import sys

    work, _ = instances.add("work")
    holder = subprocess.Popen(
        [
            sys.executable,
            "-c",
            "import sys, time; from precursor.backend import instances; "
            f"instances.claim_data_dir({work.data_dir!r}); print('ready', flush=True); "
            "sys.stdin.read()",
        ],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        assert holder.stdout is not None
        assert holder.stdout.readline().strip() == "ready"
        assert instances.state_of(work) == ("running", None)
        # A second server on the same data refuses to start, whatever its port.
        second = subprocess.run(
            [
                sys.executable,
                "-c",
                "from precursor.backend import instances; "
                f"instances.claim_data_dir({work.data_dir!r})",
            ],
            capture_output=True,
            text=True,
        )
        assert second.returncode != 0
        assert "Another Precursor is using" in second.stderr
        with pytest.raises(instances.InstanceError, match="is running"):
            instances.remove("work", delete_data=True)
        assert Path(work.data_dir).is_dir()
    finally:
        assert holder.stdin is not None
        holder.stdin.close()
        holder.wait(timeout=10)

    # The OS released the claim with the process.
    assert instances.state_of(work) == ("stopped", None)
    assert instances.remove("work", delete_data=True)[1] is True


def test_claiming_twice_in_one_process_is_harmless(tmp_path: Path) -> None:
    instances.claim_data_dir(str(tmp_path))
    instances.claim_data_dir(str(tmp_path))
    assert instances.data_dir_in_use(str(tmp_path)) is True
    assert instances.data_dir_in_use(str(tmp_path / "other")) is False


def test_a_server_starting_after_removal_finds_it_unregistered() -> None:
    work, _ = instances.add("work")
    instances.select(["--instance", "work"])
    instances.remove("work")
    with pytest.raises(instances.DataDirInUseError, match="no longer registered"):
        instances.claim_data_dir(work.data_dir)


def test_remove_deletes_everything_including_the_claim_file() -> None:
    work, _ = instances.add("work")
    Path(work.data_dir, "workspaces", "x").mkdir(parents=True)
    Path(work.data_dir, "precursor.db").write_text("", encoding="utf-8")
    assert instances.remove("work", delete_data=True)[1] is True
    assert not Path(work.data_dir).exists()


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_a_symlinked_instance_directory_is_never_deleted_through(
    _isolated: Path, tmp_path: Path
) -> None:
    target = tmp_path / "elsewhere"
    target.mkdir()
    (target / "precious.txt").write_text("keep me", encoding="utf-8")
    (_isolated / "instances").mkdir()
    (_isolated / "instances" / "work").symlink_to(target, target_is_directory=True)

    instances.add("work")
    assert instances.remove("work", delete_data=True)[1] is False
    assert (target / "precious.txt").read_text(encoding="utf-8") == "keep me"


def test_re_adding_appends_the_port_on_its_own_line(_isolated: Path) -> None:
    work, _ = instances.add("work")
    instances.remove("work")
    work.env_file.write_text("PRECURSOR_LOG_LEVEL=debug", encoding="utf-8")  # no newline

    _, port = instances.add("work")
    assert instances.env_file_value(work.env_file, "PRECURSOR_LOG_LEVEL") == "debug"
    assert instances.env_file_port(work.env_file) == port


def test_startup_fails_when_the_claim_cannot_be_taken(tmp_path: Path) -> None:
    # Something that isn't a file where the lock should be.
    (tmp_path / "in-use.lock").mkdir()
    with pytest.raises(instances.DataDirInUseError, match="Could not lock"):
        instances.claim_data_dir(str(tmp_path))


def test_version_tells_which_instance_serves_the_window() -> None:
    from precursor.backend.routers.version import version_info

    info = version_info()
    assert (info.instance_name, info.instance_count) == ("default", 1)

    instances.add("work", color="#2f81f7")
    instances.select(["--instance", "work"])
    info = version_info()
    assert (info.instance_name, info.instance_color, info.instance_count) == ("work", "#2f81f7", 2)


def test_only_a_hex_colour_reaches_the_ui(_isolated: Path) -> None:
    with pytest.raises(instances.InstanceError, match="Invalid colour"):
        instances.add("work", color="red;}")
    # A colour edited by hand into the registry is dropped, not passed on.
    (_isolated / "instances.json").write_text(
        json.dumps({"instances": [{"name": "work", "data_dir": "x", "color": "url(x)"}]}),
        encoding="utf-8",
    )
    assert instances.valid_color(instances.find("work").color) == ""  # type: ignore[union-attr]
    assert instances.valid_color("#abc") == "#abc"


def test_set_changes_the_colour_the_app_shows(capsys: pytest.CaptureFixture) -> None:
    from precursor.backend.routers.version import version_info

    instances.add("work")
    instances.select(["--instance", "work"])
    assert version_info().instance_color == ""

    # Live from the registry: no restart needed.
    assert instance_cli.main(["set", "work", "--color", "Violet"]) == 0
    assert version_info().instance_color == instances.NAMED_COLORS["violet"]
    assert instance_cli.main(["set", "work", "--color", "#ABC"]) == 0
    assert instances.find("work").color == "#abc"  # type: ignore[union-attr]
    assert instance_cli.main(["set", "work", "--clear-color"]) == 0
    assert version_info().instance_color == ""

    assert instance_cli.main(["set", "work", "--color", "nope"]) == 1
    assert instance_cli.main(["set", "work", "--color", " "]) == 1
    assert instance_cli.main(["set", "default", "--color", "red"]) == 1
    assert instance_cli.main(["set", "ghost", "--color", "red"]) == 1
    assert "Unknown instance 'ghost'" in capsys.readouterr().err


def test_add_takes_a_colour_name() -> None:
    work, _ = instances.add("work", color="emerald")
    assert work.color == instances.NAMED_COLORS["emerald"]

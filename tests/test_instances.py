"""Named instances: registry, selection before settings load, the CLI (#569)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from precursor.backend import __main__ as entry
from precursor.backend import config, instance_cli, instances, service_cli, supervisor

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
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setattr(instances, "root", lambda: root)
    monkeypatch.setattr(entry, "_port_free", lambda _host, _port: True)
    # `select` writes these into os.environ. Set then delete, so monkeypatch
    # records each one (it ignores deleting an absent key) and restores it.
    for key in _EXPORTED:
        monkeypatch.setenv(key, "")
        monkeypatch.delenv(key)
    config.get_settings.cache_clear()
    yield root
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


def test_login_items_stay_default_only(capsys: pytest.CaptureFixture) -> None:
    instances.add("work")
    instances.select(["--instance", "work"])
    assert service_cli.main(["install"]) == 1
    assert service_cli.main(["uninstall"]) == 1
    assert "not supported for a named instance" in capsys.readouterr().err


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


def test_a_named_instance_never_drives_the_default_login_item(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from precursor.backend import autostart

    monkeypatch.setattr(autostart, "info", lambda _unit: SimpleNamespace(controllable=True))
    assert supervisor.managed_unit() is autostart.APP

    instances.add("work")
    instances.select(["--instance", "work"])
    assert supervisor.managed_unit() is None

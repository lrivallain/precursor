"""Renaming a named instance, and the port "Add" suggests (#590)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from precursor.backend import __main__ as entry
from precursor.backend import autostart, config, instance_cli, instances
from tests.support import isolate_instances


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    yield isolate_instances(monkeypatch, tmp_path)
    config.get_settings.cache_clear()


def test_rename_moves_the_directory_it_owns_and_keeps_the_colour(_isolated: Path) -> None:
    work, port = instances.add("work", color="violet")
    Path(work.data_dir, "precursor.db").write_text("db", encoding="utf-8")

    renamed = instances.rename("work", "office")

    assert renamed.name == "office"
    assert renamed.color == instances.NAMED_COLORS["violet"]
    assert Path(renamed.data_dir) == _isolated / "instances" / "office"
    assert Path(renamed.data_dir, "precursor.db").read_text(encoding="utf-8") == "db"
    assert not Path(work.data_dir).exists()
    assert instances.find("work") is None
    assert instances.find("office") == renamed
    assert instances.port_of(renamed) == port
    assert instances.owns_data(renamed)


def test_rename_keeps_a_directory_somebody_pointed_the_registry_at(_isolated: Path) -> None:
    elsewhere = _isolated.parent / "elsewhere"
    elsewhere.mkdir()
    instances._save([instances.Instance(name="work", data_dir=str(elsewhere))])

    renamed = instances.rename("work", "office")

    assert renamed.data_dir == str(elsewhere)
    assert elsewhere.is_dir()
    assert not instances.owns_data(renamed)


def test_rename_keeps_the_registry_order() -> None:
    instances.add("a")
    instances.add("b")
    instances.add("c")
    instances.rename("b", "z")
    assert [i.name for i in instances.named()] == ["a", "z", "c"]


@pytest.mark.parametrize(
    ("old", "new", "match"),
    [
        ("default", "x", "keeps its name"),
        ("ghost", "x", "Unknown instance"),
        ("work", "personal", "already exists"),
        ("work", "Bad Name", "Invalid instance name"),
        ("work", "default", "built-in"),
        ("work", "tray", "reserved"),
    ],
)
def test_rename_refuses(old: str, new: str, match: str) -> None:
    instances.add("work")
    instances.add("personal")
    with pytest.raises(instances.InstanceError, match=match):
        instances.rename(old, new)
    assert [i.name for i in instances.named()] == ["work", "personal"]


def test_rename_refuses_a_running_instance(monkeypatch: pytest.MonkeyPatch) -> None:
    work, _ = instances.add("work")
    Path(work.data_dir, "runtime.json").write_text(
        json.dumps({"pid": os.getpid(), "url": "http://127.0.0.1:8001/"}), encoding="utf-8"
    )
    with pytest.raises(instances.InstanceError, match="is running"):
        instances.rename("work", "office")
    assert Path(work.data_dir).is_dir()

    monkeypatch.setattr(entry, "_port_free", lambda _host, _port: False)
    Path(work.data_dir, "runtime.json").unlink()
    with pytest.raises(instances.InstanceError, match="is running"):
        instances.rename("work", "office")
    assert instances.find("work") is not None


def test_rename_refuses_an_instance_with_a_login_item() -> None:
    instances.add("work")
    plist = autostart._target_path(autostart.app_unit("work"))
    assert plist is not None
    plist.write_text("", encoding="utf-8")
    with pytest.raises(instances.InstanceError, match="login item"):
        instances.rename("work", "office")
    assert instances.find("work") is not None


def test_rename_refuses_a_target_directory_that_exists(_isolated: Path) -> None:
    work, _ = instances.add("work")
    (_isolated / "instances" / "office").mkdir()
    with pytest.raises(instances.InstanceError, match="already exists"):
        instances.rename("work", "office")
    assert instances.find("work") == work


def test_a_failed_move_puts_the_registry_back(monkeypatch: pytest.MonkeyPatch) -> None:
    work, _ = instances.add("work")

    def refuse(self: Path, target: str) -> Path:
        raise PermissionError("busy")

    monkeypatch.setattr(Path, "rename", refuse)
    with pytest.raises(instances.InstanceError, match="Could not move"):
        instances.rename("work", "office")
    assert [i.name for i in instances.named()] == ["work"]
    assert Path(work.data_dir).is_dir()


def test_a_server_for_the_old_name_finds_it_unregistered() -> None:
    work, _ = instances.add("work")
    instances.select(["--instance", "work"])
    instances.rename("work", "office")
    with pytest.raises(instances.DataDirInUseError, match="no longer registered"):
        instances.claim_data_dir(work.data_dir)


def test_cli_rename(capsys: pytest.CaptureFixture[str]) -> None:
    instances.add("work")
    assert instance_cli.main(["rename", "work", "office"]) == 0
    assert "'work' is now 'office'" in capsys.readouterr().out
    assert instance_cli.main(["rename", "ghost", "x"]) == 1
    assert "Unknown instance 'ghost'" in capsys.readouterr().err


def test_suggest_port_is_what_add_would_pick(monkeypatch: pytest.MonkeyPatch) -> None:
    assert instances.suggest_port() == 8001
    instances.add("work", port=9100)
    assert instances.suggest_port() == 9101
    _, port = instances.add("personal")
    assert port == 9101

    monkeypatch.setattr(entry, "_port_free", lambda _host, _port: False)
    assert instances.suggest_port() == 0


def test_env_file_of_default_is_the_one_it_reads(_isolated: Path) -> None:
    work, _ = instances.add("work")
    assert instances.env_file_of(work) == work.env_file
    # A checkout's default reads the repository's `.env`, the root's parent here.
    assert instances.env_file_of(instances.default_instance()) == _isolated.parent / ".env"


@pytest.mark.parametrize("resolved", [False, True])
def test_rename_refuses_an_env_naming_a_path_inside_the_directory(
    _isolated: Path, resolved: bool
) -> None:
    """Moved, the directory would leave that setting pointing at the old place."""
    work, _ = instances.add("work")
    source = Path(work.data_dir)
    named = source.resolve() if resolved else source
    with work.env_file.open("a", encoding="utf-8") as env:
        env.write(f"PRECURSOR_DATABASE_URL=sqlite+aiosqlite:///{named}/other.db\n")

    with pytest.raises(instances.InstanceError, match="names a path inside"):
        instances.rename("work", "office")

    assert instances.find("work") == work
    assert source.is_dir()


def test_rename_keeps_an_env_naming_a_directory_it_doesnt_move(_isolated: Path) -> None:
    elsewhere = _isolated.parent / "elsewhere"
    elsewhere.mkdir()
    (elsewhere / ".env").write_text(f"PRECURSOR_SKILLS_DIR={elsewhere}/skills\n", encoding="utf-8")
    instances._save([instances.Instance(name="work", data_dir=str(elsewhere))])
    assert instances.rename("work", "office").data_dir == str(elsewhere)

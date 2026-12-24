"""The default instance's shown name and colour, kept in the registry."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path

import pytest

from precursor.backend import config, default_label, instance_cli, instances
from precursor.backend.manager import api
from precursor.backend.routers.version import version_info
from tests.support import fake_running, isolate_instances


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Path]:
    monkeypatch.setenv("PRECURSOR_DATA_DIR", str(tmp_path / "default"))
    yield isolate_instances(monkeypatch, tmp_path)
    config.get_settings.cache_clear()


def test_a_label_is_shown_and_default_keeps_its_name() -> None:
    instances.add("work")
    shown = default_label.set_label("home")

    assert (shown.name, shown.label, shown.shown_name) == ("default", "home", "home")
    assert instances.find("default") == shown
    assert instances.find("home") is None  # commands still name it `default`
    info = version_info()
    assert (info.instance_name, info.instance_label) == ("default", "home")

    # Back to its own name.
    assert default_label.set_label("default").shown_name == "default"
    assert version_info().instance_label == "default"


def test_the_registry_keeps_the_default_look_across_changes(_isolated: Path) -> None:
    default_label.set_label("home")
    instances.set_color("default", "teal")
    instances.add("work")
    instances.rename("work", "office")
    instances.set_color("office", "red")
    instances.remove("office")

    saved = json.loads((_isolated / "instances.json").read_text(encoding="utf-8"))
    assert saved == {"instances": [], "default": {"label": "home", "color": "#14b8a6"}}
    default = instances.default_instance()
    assert (default.label, default.color) == ("home", "#14b8a6")


def test_named_instances_are_saved_without_a_label(_isolated: Path) -> None:
    instances.add("work", color="violet")
    saved = json.loads((_isolated / "instances.json").read_text(encoding="utf-8"))
    assert saved["instances"][0].keys() == {"name", "data_dir", "color"}
    assert "default" not in saved


@pytest.mark.parametrize(
    ("label", "match"),
    [("work", "already exists"), ("Bad Name", "Invalid instance name"), ("tray", "reserved")],
)
def test_a_label_follows_the_naming_rules(label: str, match: str) -> None:
    instances.add("work")
    with pytest.raises(instances.InstanceError, match=match):
        default_label.set_label(label)
    assert instances.default_instance().label == ""


def test_a_named_instance_cant_take_the_default_label() -> None:
    instances.add("work")
    default_label.set_label("home")
    with pytest.raises(instances.InstanceError, match="'home' already exists"):
        instances.add("home")
    with pytest.raises(instances.InstanceError, match="'home' already exists"):
        instances.rename("work", "home")


def test_default_takes_a_colour_shown_live() -> None:
    instances.add("work")
    assert version_info().instance_color == ""

    assert instances.set_color("default", "#ABC").color == "#abc"
    assert version_info().instance_color == "#abc"
    assert instances.set_color("default", "").color == ""
    assert version_info().instance_color == ""


def test_a_hand_edited_default_entry_is_checked(_isolated: Path) -> None:
    (_isolated / "instances.json").write_text(
        json.dumps({"instances": [], "default": {"label": "Not A Name", "color": "url(x)"}}),
        encoding="utf-8",
    )
    default = instances.default_instance()
    assert (default.label, default.color) == ("", "")
    (_isolated / "instances.json").write_text(json.dumps({"default": "x"}), encoding="utf-8")
    assert instances.default_instance().label == ""


@pytest.mark.parametrize("label", ["work", "tray", "default"])
def test_a_hand_edited_label_set_label_would_refuse_is_dropped(_isolated: Path, label: str) -> None:
    work = {"name": "work", "data_dir": "x", "color": ""}
    (_isolated / "instances.json").write_text(
        json.dumps({"instances": [work], "default": {"label": label}}), encoding="utf-8"
    )
    assert instances.default_instance().shown_name == "default"


def test_cli_renames_and_colours_default(capsys: pytest.CaptureFixture[str]) -> None:
    assert instance_cli.main(["rename", "default", "home"]) == 0
    out = capsys.readouterr().out
    assert "now shown as 'home'" in out and "--instance default" in out

    assert instance_cli.main(["list"]) == 0
    assert capsys.readouterr().out.startswith("default (home)")

    assert instance_cli.main(["set", "default", "--color", "red"]) == 0
    assert "#ef4444" in capsys.readouterr().out
    assert instance_cli.main(["set", "default", "--clear-color"]) == 0
    assert "Precursor logo" in capsys.readouterr().out


def test_manager_renames_a_running_default(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_running(monkeypatch, "default")
    manager = api.ManagerApi()
    row = next(r for r in manager.rename("default", "home")["instances"] if r["is_default"])
    assert (row["name"], row["label"], row["running"]) == ("default", "home", True)

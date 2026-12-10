"""A login item around a rename or a removal (#590): moved, and put back on failure.

The manager's bridge and ``precursor instance rename`` share the flow
(``login_item.rename_with_login_item``).
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from precursor.backend import autostart, config, instance_cli, instances
from precursor.backend.manager import api, login_item
from tests.support import fake_login_items, isolate_instances, record_supervisor


@pytest.fixture(autouse=True)
def _registry(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    monkeypatch.setenv("PRECURSOR_DATA_DIR", str(tmp_path / "default"))
    root = isolate_instances(monkeypatch, tmp_path)
    yield root
    config.get_settings.cache_clear()


def _with_login_item(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    instances.add("work")
    seen = fake_login_items(monkeypatch)
    autostart.install(autostart.app_unit("work"))
    seen.clear()
    return seen


def _refuse_installs(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(unit: autostart.Unit) -> None:
        raise autostart.AutostartError("launchctl said no")

    monkeypatch.setattr(autostart, "install", refuse)


# --- remove -------------------------------------------------------------------


def test_a_failed_removal_puts_the_login_item_back(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = _with_login_item(monkeypatch)
    stops = record_supervisor(monkeypatch, "stop")

    def broken(name: str, *, delete_data: bool) -> None:
        raise instances.InstanceError("disk full")

    monkeypatch.setattr(instances, "remove", broken)
    with pytest.raises(instances.InstanceError, match=r"^disk full$"):
        api.ManagerApi().remove("work", True)

    assert seen == [("uninstall", "work"), ("install", "work")]
    assert stops == [("stop", "work")]
    assert login_item.installed("work")


def test_a_failed_removal_says_when_the_item_cant_come_back(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _with_login_item(monkeypatch)
    record_supervisor(monkeypatch, "stop")

    def broken(name: str, *, delete_data: bool) -> None:
        raise instances.InstanceError("disk full")

    monkeypatch.setattr(instances, "remove", broken)
    _refuse_installs(monkeypatch)
    with pytest.raises(
        instances.InstanceError,
        match=r"^disk full; and its login item could not be restored: launchctl said no$",
    ):
        api.ManagerApi().remove("work", False)


# --- rename -------------------------------------------------------------------


def test_a_failed_rename_says_when_the_item_cant_come_back(
    monkeypatch: pytest.MonkeyPatch, _registry: Path
) -> None:
    _with_login_item(monkeypatch)
    record_supervisor(monkeypatch, "stop")
    (_registry / "instances" / "office").mkdir()
    _refuse_installs(monkeypatch)

    with pytest.raises(
        instances.InstanceError,
        match=r"already exists.*; and its login item could not be restored: launchctl said no",
    ):
        api.ManagerApi().rename("work", "office")
    assert instances.find("work") is not None


def test_a_rename_whose_item_cant_be_registered_again_says_so(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _with_login_item(monkeypatch)
    record_supervisor(monkeypatch, "stop")
    _refuse_installs(monkeypatch)

    with pytest.raises(instances.InstanceError, match="Renamed to 'office', but its login item"):
        api.ManagerApi().rename("work", "office")
    assert instances.find("office") is not None


# --- the CLI ------------------------------------------------------------------


def test_cli_rename_moves_the_login_item(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen = _with_login_item(monkeypatch)
    stops = record_supervisor(monkeypatch, "stop")

    assert instance_cli.main(["rename", "work", "office"]) == 0

    assert "'work' is now 'office'" in capsys.readouterr().out
    assert seen == [("uninstall", "work"), ("install", "office")]
    assert stops == [("stop", "office")]
    assert login_item.installed("office") and not login_item.installed("work")


def test_cli_rename_puts_the_login_item_back_on_failure(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], _registry: Path
) -> None:
    seen = _with_login_item(monkeypatch)
    record_supervisor(monkeypatch, "stop")
    (_registry / "instances" / "office").mkdir()

    assert instance_cli.main(["rename", "work", "office"]) == 1

    assert "already exists" in capsys.readouterr().err
    assert seen == [("uninstall", "work"), ("install", "work")]
    assert login_item.installed("work")


def test_cli_rename_leaves_a_running_instances_login_item_alone(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    seen = _with_login_item(monkeypatch)
    work = instances.find("work")
    assert work is not None
    Path(work.data_dir, "runtime.json").write_text(
        json.dumps({"pid": os.getpid(), "url": "http://127.0.0.1:8001/"}), encoding="utf-8"
    )

    assert instance_cli.main(["rename", "work", "office"]) == 1

    assert "running: stop it first" in capsys.readouterr().err
    assert seen == []


def test_cli_rename_reports_a_login_item_that_wont_go(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _with_login_item(monkeypatch)

    def refuse(unit: autostart.Unit) -> None:
        raise autostart.AutostartError("launchctl bootout failed")

    monkeypatch.setattr(autostart, "uninstall", refuse)
    assert instance_cli.main(["rename", "work", "office"]) == 1
    assert "launchctl bootout failed" in capsys.readouterr().err
    assert instances.find("work") is not None

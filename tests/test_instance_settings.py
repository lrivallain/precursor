"""The ``default`` instance's settings and the shared update preferences, read
from a process running as a named instance (#569)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from precursor.backend import config, instances, scoped_settings
from precursor.backend.services import update_prefs, updates
from tests.support import add_work, isolate_with_default


@pytest.fixture(autouse=True)
def _isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    yield isolate_with_default(monkeypatch, tmp_path)
    config.get_settings.cache_clear()


def _work() -> instances.Instance:
    return add_work()


def test_an_instances_settings_ignore_what_this_process_selected(tmp_path: Path) -> None:
    work = _work()
    default_before = instances.default_instance().settings().data_dir
    instances.select(["--instance", "work"])

    assert config.get_settings().data_dir == work.data_dir
    default = instances.default_instance().settings()
    assert default.instance == "default"
    assert default.data_dir != work.data_dir
    assert default.database_url != work.database_url
    # …and the selection is still in place afterwards.
    assert os.environ["PRECURSOR_INSTANCE"] == "work"
    assert default_before  # the default resolved before any selection, too


def test_defaults_settings_leave_this_processs_environment_alone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Another thread spawning a child meanwhile must still hand it `work`'s variables."""
    _work()
    instances.select(["--instance", "work"])
    monkeypatch.setenv("PRECURSOR_PORT", "9100")
    before = dict(os.environ)
    seen: list[dict[str, str]] = []
    real = scoped_settings._DotEnvSource._read_env_file

    def watching(self: Any, file_path: Path) -> Any:
        seen.append(dict(os.environ))
        return real(self, file_path)

    monkeypatch.setattr(scoped_settings._DotEnvSource, "_read_env_file", watching)
    env_file = instances.env_file_of(instances.default_instance())
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text("", encoding="utf-8")
    default = instances.default_instance().settings()
    assert seen == [before]
    assert (default.instance, default.port) == ("default", 8000)


def test_default_still_reads_its_own_env_for_what_work_exported(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _work()
    env_file = instances.env_file_of(instances.default_instance())
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text(
        "PRECURSOR_PORT=8123\nPRECURSOR_DATABASE_URL=sqlite+aiosqlite:///elsewhere.db\n",
        encoding="utf-8",
    )
    instances.select(["--instance", "work"])
    monkeypatch.setenv("PRECURSOR_PORT", "9100")  # the port `work` bound
    default = instances.default_instance().settings()
    assert default.port == 8123
    assert default.database_url == "sqlite+aiosqlite:///elsewhere.db"


def test_defaults_env_references_skip_what_work_exported() -> None:
    _work()
    env_file = instances.env_file_of(instances.default_instance())
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text(
        "PRECURSOR_DATABASE_URL=${PRECURSOR_DATABASE_URL:-sqlite+aiosqlite:///fallback.db}\n",
        encoding="utf-8",
    )
    instances.select(["--instance", "work"])
    assert instances.default_instance().settings().database_url == "sqlite+aiosqlite:///fallback.db"


def test_concurrent_update_prefs_saves_keep_every_change() -> None:
    import threading

    errors: list[BaseException] = []

    def _save(key: str) -> None:
        try:
            update_prefs.save(**{key: key == "notifications_enabled"})
        except OSError as exc:  # the unlocked race: another save took the .tmp
            errors.append(exc)

    keys = ["checks_enabled", "notifications_enabled"] * 10
    threads = [threading.Thread(target=_save, args=(k,)) for k in keys]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    prefs = update_prefs.load()
    assert (prefs.checks_enabled, prefs.notifications_enabled) == (False, True)


def test_update_prefs_are_shared_and_read_the_old_file_once(_isolated: Path) -> None:
    legacy = Path(config.get_settings().data_dir) / "update-prefs.json"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text(json.dumps({"checks_enabled": False}), encoding="utf-8")
    assert update_prefs.load().checks_enabled is False

    update_prefs.save(notifications_enabled=True)
    shared = json.loads((_isolated / "update-prefs.json").read_text(encoding="utf-8"))
    assert shared["checks_enabled"] is False
    assert shared["notifications_enabled"] is True

    # Every instance reads the shared file from now on.
    _work()
    instances.select(["--instance", "work"])
    assert update_prefs.load().notifications_enabled is True


def test_a_named_instance_env_gives_no_update_channel_of_its_own() -> None:
    work = _work()
    Path(work.env_file).write_text("PRECURSOR_UPDATE_CHANNEL=nightly\n", encoding="utf-8")
    instances.select(["--instance", "work"])
    assert update_prefs.load().channel == "stable"


def test_an_empty_channel_in_defaults_env_follows_the_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("PRECURSOR_UPDATE_CHANNEL", raising=False)
    env_file = instances.env_file_of(instances.default_instance())
    env_file.parent.mkdir(parents=True, exist_ok=True)
    env_file.write_text("PRECURSOR_UPDATE_CHANNEL=\n", encoding="utf-8")
    monkeypatch.setattr(updates, "__version__", "2026.7.1.dev3")
    assert update_prefs.load().channel is None
    assert updates.default_channel() == "nightly"

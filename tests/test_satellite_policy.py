"""What a satellite shares, enforced on the satellite (ADR-0003, decision 6)."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from precursor.backend.services.satellite_node import policy
from precursor.backend.services.satellite_node.policy import Policy, PolicyError, Root, locate
from precursor.backend.services.satellite_node.tools import (
    _list_dir,
    _read_file,
    _search_files,
    _write_file,
    clean_env,
)


def _policy(root: Path, **flags: bool) -> Policy:
    root.mkdir(exist_ok=True)
    return Policy(roots=(Root(path=root.resolve(), **flags),))


def test_a_path_inside_a_root_resolves(tmp_path: Path) -> None:
    shared = _policy(tmp_path / "shared")
    (tmp_path / "shared" / "a.txt").write_text("x")
    assert (
        locate(shared, str(tmp_path / "shared" / "a.txt"))
        == (tmp_path / "shared" / "a.txt").resolve()
    )


@pytest.mark.parametrize("raw", ["relative/a.txt", "", "a\x00b"])
def test_relative_empty_or_odd_paths_are_refused(tmp_path: Path, raw: str) -> None:
    with pytest.raises(PolicyError):
        locate(_policy(tmp_path / "shared"), raw)


def test_dot_dot_cannot_leave_a_root(tmp_path: Path) -> None:
    shared = _policy(tmp_path / "shared")
    (tmp_path / "secret.txt").write_text("no")
    with pytest.raises(PolicyError, match="outside the shared folders"):
        locate(shared, str(tmp_path / "shared" / ".." / "secret.txt"))


def test_a_symlink_cannot_lead_out_of_a_root(tmp_path: Path) -> None:
    shared = _policy(tmp_path / "shared")
    (tmp_path / "secret.txt").write_text("no")
    link = tmp_path / "shared" / "escape.txt"
    try:
        os.symlink(tmp_path / "secret.txt", link)
    except OSError:
        pytest.skip("symlinks need a privilege here")
    with pytest.raises(PolicyError, match="outside the shared folders"):
        locate(shared, str(link))


def test_writing_and_commands_are_off_unless_the_root_says_so(tmp_path: Path) -> None:
    shared = _policy(tmp_path / "shared")
    with pytest.raises(PolicyError, match="Writing is off"):
        locate(shared, str(tmp_path / "shared" / "new.txt"), write=True)
    with pytest.raises(PolicyError, match="Running commands is off"):
        locate(shared, str(tmp_path / "shared"), commands=True)


def test_the_deepest_root_decides(tmp_path: Path) -> None:
    outer = tmp_path / "outer"
    inner = outer / "inner"
    inner.mkdir(parents=True)
    rules = Policy(
        roots=(Root(path=outer.resolve(), write=True), Root(path=inner.resolve(), write=False))
    )
    assert locate(rules, str(outer / "a.txt"), write=True)
    with pytest.raises(PolicyError, match="Writing is off"):
        locate(rules, str(inner / "a.txt"), write=True)


def test_write_file_refuses_to_overwrite_unless_asked(tmp_path: Path) -> None:
    shared = _policy(tmp_path / "shared", write=True)
    target = tmp_path / "shared" / "sub" / "a.txt"
    assert _write_file(shared, str(target), "one", False)["overwritten"] is False
    with pytest.raises(PolicyError, match="already exists"):
        _write_file(shared, str(target), "two", False)
    assert _write_file(shared, str(target), "two", True)["overwritten"] is True
    assert target.read_text() == "two"


def test_write_file_is_capped(tmp_path: Path) -> None:
    shared = Policy(roots=_policy(tmp_path / "s", write=True).roots, max_write_bytes=1_000)
    with pytest.raises(PolicyError, match="limit"):
        _write_file(shared, str(tmp_path / "s" / "big.txt"), "x" * 1_001, False)


def test_read_list_and_search(tmp_path: Path) -> None:
    shared = Policy(roots=_policy(tmp_path / "s").roots, max_read_bytes=1_000)
    (tmp_path / "s" / "a.md").write_text("alpha\nneedle here\n")
    (tmp_path / "s" / "b.txt").write_text("needle too\n")
    read = _read_file(shared, str(tmp_path / "s" / "a.md"), 0, 5)
    assert read["content"] == "alpha" and read["truncated"] is True
    names = {e["name"] for e in _list_dir(shared, str(tmp_path / "s"))["entries"]}
    assert names == {"a.md", "b.txt"}
    found = _search_files(shared, str(tmp_path / "s"), "needle", "*.md", 10)
    assert [(Path(m["path"]).name, m["line"]) for m in found["matches"]] == [("a.md", 2)]
    with pytest.raises(PolicyError, match="Invalid pattern"):
        _search_files(shared, str(tmp_path / "s"), "(", "*", 10)


def test_a_policy_file_is_parsed_strictly(tmp_path: Path) -> None:
    root = tmp_path / "shared"
    root.mkdir()
    good = {"roots": [{"path": str(root), "write": True}], "command_timeout_seconds": 30}
    parsed = policy.parse(good)
    assert parsed.roots[0].write and not parsed.roots[0].commands
    assert parsed.command_timeout_seconds == 30
    for bad in (
        [],
        {"roots": [{"path": str(root), "delete": True}]},
        {"roots": [{"path": "relative"}]},
        {"roots": [{"path": str(tmp_path / "missing")}]},
        {"roots": [{"path": str(root), "write": "yes"}]},
        {"max_read_bytes": 0},
        {"surprise": 1},
    ):
        with pytest.raises(PolicyError):
            policy.parse(bad)


def test_a_missing_policy_shares_nothing_and_the_template_keeps_an_edit(tmp_path: Path) -> None:
    assert policy.load(tmp_path).roots == ()
    assert policy.write_template(tmp_path) == tmp_path / "policy.json"
    (tmp_path / "policy.json").write_text(json.dumps({"roots": []}) + "\n")
    assert policy.write_template(tmp_path) is None
    (tmp_path / "policy.json").write_text("{not json")
    with pytest.raises(PolicyError):
        policy.load(tmp_path)


def test_commands_do_not_inherit_precursor_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PRECURSOR_DATA_DIR", "/secret")
    monkeypatch.setenv("SOMETHING_ELSE", "kept")
    env = clean_env()
    assert "PRECURSOR_DATA_DIR" not in env and env["SOMETHING_ELSE"] == "kept"


def test_another_spelling_cannot_reach_a_read_only_folder_on_a_case_insensitive_disk(
    tmp_path: Path,
) -> None:
    outer = tmp_path / "proj"
    inner = outer / "secret"
    inner.mkdir(parents=True)
    rules = Policy(
        roots=(
            Root(path=outer.resolve(), write=True, folds_case=True),
            Root(path=inner.resolve(), write=False, folds_case=True),
        )
    )
    with pytest.raises(PolicyError, match="Writing is off"):
        locate(rules, str(outer / "SECRET" / "x.txt"), write=True)


def test_a_non_positive_read_size_is_refused(tmp_path: Path) -> None:
    shared = _policy(tmp_path / "s")
    (tmp_path / "s" / "a.txt").write_text("x" * 50)
    for bad in (0, -2):
        with pytest.raises(PolicyError, match="max_bytes"):
            _read_file(shared, str(tmp_path / "s" / "a.txt"), 0, bad)


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="named pipes are POSIX")
def test_a_search_skips_named_pipes(tmp_path: Path) -> None:
    shared = _policy(tmp_path / "s")
    os.mkfifo(tmp_path / "s" / "pipe")
    (tmp_path / "s" / "a.txt").write_text("needle\n")
    found = _search_files(shared, str(tmp_path / "s"), "needle", "*", 10)
    assert [Path(m["path"]).name for m in found["matches"]] == ["a.txt"]


def test_a_search_stops_at_its_budget_inside_a_file(tmp_path: Path) -> None:
    shared = _policy(tmp_path / "s")
    (tmp_path / "s" / "many.txt").write_text("x\n" * 10_000)
    found = _search_files(shared, str(tmp_path / "s"), "", "*", 1)
    assert len(found["matches"]) == 1 and found["truncated"] is True


def test_a_file_created_meanwhile_is_not_replaced(tmp_path: Path) -> None:
    from precursor.backend.services.satellite_node.tools import _publish

    target = tmp_path / "a.txt"
    target.write_text("someone else's")
    tmp = tmp_path / ".precursor-tmp"
    tmp.write_text("mine")
    with pytest.raises(PolicyError, match="not replaced"):
        _publish(str(tmp), target, overwrite=False)
    assert target.read_text() == "someone else's"
    _publish(str(tmp), target, overwrite=True)
    assert target.read_text() == "mine"

"""Widening is judged by effective rights, not by the edit (ADR-0003 §16, #726)."""

from __future__ import annotations

from pathlib import Path

from precursor.backend.services.satellite_node.policy import Policy, Root
from precursor.backend.services.satellite_node.widening import classify


def _root(path: Path, *, write: bool = False, commands: bool = False) -> Root:
    path.mkdir(parents=True, exist_ok=True)
    return Root(path=path.resolve(), write=write, commands=commands)


def _policy(*roots: Root, **limits: int) -> Policy:
    return Policy(roots=roots, **limits)


def test_the_same_policy_changes_nothing(tmp_path: Path) -> None:
    p = _policy(_root(tmp_path / "a"))
    change = classify(p, p)
    assert change.empty and not change.widens


def test_adding_a_folder_or_a_right_widens(tmp_path: Path) -> None:
    a = _root(tmp_path / "a")
    assert classify(_policy(), _policy(a)).widens
    assert classify(_policy(a), _policy(_root(tmp_path / "a", write=True))).widens
    assert classify(_policy(a), _policy(_root(tmp_path / "a", commands=True))).widens


def test_removing_or_turning_off_narrows(tmp_path: Path) -> None:
    a_full = _root(tmp_path / "a", write=True, commands=True)
    a_read = _root(tmp_path / "a")
    assert not classify(_policy(a_full), _policy(a_read)).widens
    assert not classify(_policy(a_full), _policy()).widens


def test_removing_a_read_only_folder_inside_a_writable_one_widens(tmp_path: Path) -> None:
    outer = _root(tmp_path / "projects", write=True)
    inner = _root(tmp_path / "projects" / "private")
    change = classify(_policy(outer, inner), _policy(outer))
    assert change.widens
    assert change.widening == (str(inner.path),)


def test_removing_a_writable_folder_inside_a_read_only_one_narrows(tmp_path: Path) -> None:
    outer = _root(tmp_path / "projects")
    inner = _root(tmp_path / "projects" / "scratch", write=True)
    assert not classify(_policy(outer, inner), _policy(outer)).widens


def test_turning_a_right_off_on_a_nested_folder_narrows(tmp_path: Path) -> None:
    outer = _root(tmp_path / "projects", write=True)
    inner_w = _root(tmp_path / "projects" / "private", write=True)
    inner_r = _root(tmp_path / "projects" / "private")
    assert not classify(_policy(outer, inner_w), _policy(outer, inner_r)).widens


def test_a_mixed_change_widens_as_a_whole(tmp_path: Path) -> None:
    a = _root(tmp_path / "a", write=True)
    b = _root(tmp_path / "b")
    change = classify(_policy(a), _policy(b))
    assert change.widens and len(change.paths) == 2


def test_raising_a_limit_widens_and_lowering_it_narrows(tmp_path: Path) -> None:
    assert classify(_policy(), _policy(command_timeout_seconds=600)).widens
    assert not classify(_policy(), _policy(command_timeout_seconds=30)).widens


def test_resuming_always_widens(tmp_path: Path) -> None:
    p = _policy(_root(tmp_path / "a"))
    change = classify(p, p, resume=True)
    assert change.widens and change.widening == ("resume",)


def test_opening_a_folder_to_agents_widens_and_closing_it_narrows(tmp_path: Path) -> None:
    """An agent's shell reaches anything the account can: approved on the laptop (#703)."""
    path = (tmp_path / "work").resolve()
    path.mkdir()
    read_only, with_agents = Root(path=path), Root(path=path, agents=True)
    opening = classify(_policy(read_only), _policy(with_agents))
    assert opening.widens and opening.widening == (str(path),)
    assert opening.as_dict()["paths"][0]["after"]["agents"] is True
    assert not classify(_policy(with_agents), _policy(read_only)).widens

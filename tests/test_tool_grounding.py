"""Precursor's own tool calls are pinned to the conversation running the turn (#579)."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any, Literal

import pytest

from precursor.backend.db import SessionLocal, init_db
from precursor.backend.models import Chat, Topic
from precursor.backend.services import turn_engine
from precursor.backend.services.llm.base import ToolCallRequest
from precursor.backend.services.mcp.client import MCPToolDef
from precursor.backend.services.tool_grounding import TurnCaller, ground_session_calls
from precursor.backend.services.turn_engine import AssistantToolCallsTurn, ToolResultTurn
from tests.test_turn_engine_branches import _frames, _loop, _Provider, stream  # noqa: F401

TOOLS = {
    "precursor__spawn_session": ("precursor", "spawn_session"),
    "precursor__list_sub_sessions": ("precursor", "list_sub_sessions"),
    "other__spawn_session": ("other", "spawn_session"),
}
OTHER = "11111111-2222-3333-4444-555555555555"


def _call(name: str, args: Any) -> ToolCallRequest:
    return ToolCallRequest("c", name, args if isinstance(args, str) else json.dumps(args))


async def _conversation(kind: str) -> tuple[int, str]:
    await init_db()
    async with SessionLocal() as session:
        stamp = datetime.now(UTC).timestamp()
        row: Topic | Chat = (
            Topic(title="Lead", slug=f"lead-{stamp}")
            if kind == "topic"
            else Chat(title="Lead", slug=f"lead-{stamp}")
        )
        session.add(row)
        await session.commit()
        return row.id, row.public_id


@pytest.mark.parametrize("kind", ["topic", "chat"])
async def test_a_spawn_is_always_the_running_conversations_child(
    kind: Literal["topic", "chat"],
) -> None:
    row_id, public_id = await _conversation(kind)
    named = _call(
        "precursor__spawn_session", {"kind": "chat", "prompt": "x", "parent_conversation_id": OTHER}
    )
    omitted = _call("precursor__spawn_session", {"kind": "chat", "prompt": "y"})
    await ground_session_calls([named, omitted], TOOLS, TurnCaller(kind, row_id))
    for call in (named, omitted):
        assert json.loads(call.arguments)["parent_conversation_id"] == public_id


async def test_listing_children_defaults_to_the_running_conversation_only() -> None:
    row_id, public_id = await _conversation("chat")
    explicit = _call("precursor__list_sub_sessions", {"parent_conversation_id": OTHER})
    omitted = _call("precursor__list_sub_sessions", {})
    await ground_session_calls([explicit, omitted], TOOLS, TurnCaller("chat", row_id))
    assert json.loads(explicit.arguments)["parent_conversation_id"] == OTHER
    assert json.loads(omitted.arguments)["parent_conversation_id"] == public_id


async def test_other_servers_bad_arguments_and_no_caller_are_left_alone() -> None:
    row_id, _public_id = await _conversation("chat")
    foreign = _call("other__spawn_session", {"parent_conversation_id": OTHER})
    broken = _call("precursor__spawn_session", "not json")
    listed = _call("precursor__spawn_session", "[1, 2]")
    await ground_session_calls([foreign, broken, listed], TOOLS, TurnCaller("chat", row_id))
    assert json.loads(foreign.arguments) == {"parent_conversation_id": OTHER}
    assert (broken.arguments, listed.arguments) == ("not json", "[1, 2]")

    untouched = _call("precursor__spawn_session", {"parent_conversation_id": OTHER})
    await ground_session_calls([untouched], TOOLS, None)
    assert json.loads(untouched.arguments)["parent_conversation_id"] == OTHER


async def test_the_public_id_is_read_once_per_turn(monkeypatch: pytest.MonkeyPatch) -> None:
    caller = TurnCaller("chat", 1, public_id="known")
    monkeypatch.setattr("precursor.backend.services.tool_grounding.SessionLocal", None)
    calls = [_call("precursor__spawn_session", {}) for _ in range(2)]
    await ground_session_calls(calls, TOOLS, caller)
    assert all(json.loads(c.arguments)["parent_conversation_id"] == "known" for c in calls)


async def test_the_tool_loop_runs_and_records_the_pinned_parent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    row_id, public_id = await _conversation("topic")
    ran: list[dict[str, Any]] = []

    async def execute(_active: Any, call: Any, _timeout: float) -> Any:
        ran.append(json.loads(call.arguments))
        yield ToolResultTurn(call, "spawned", False, None)

    monkeypatch.setattr(turn_engine, "execute_tool_call", execute)
    spawn = MCPToolDef(server="precursor", name="spawn_session", description="", input_schema={})
    active = SimpleNamespace(
        tools=[spawn], tool_to_server={"precursor__spawn_session": ("precursor", "spawn_session")}
    )
    provider = _Provider(
        [
            _call(
                "precursor__spawn_session",
                {"kind": "chat", "prompt": "go", "parent_conversation_id": OTHER},
            )
        ],
        "Done",
    )
    events = await _loop(provider, active=active, caller=("topic", row_id))
    assert ran == [{"kind": "chat", "prompt": "go", "parent_conversation_id": public_id}]
    stored = next(ev for ev in events if isinstance(ev, AssistantToolCallsTurn))
    assert public_id in stored.openai_tool_calls[0]["function"]["arguments"]


async def test_a_spawn_from_a_deleted_conversation_keeps_no_parent_of_the_models() -> None:
    call = _call("precursor__spawn_session", {"parent_conversation_id": OTHER})
    await ground_session_calls([call], TOOLS, TurnCaller("chat", 10**9))
    assert json.loads(call.arguments)["parent_conversation_id"] == "deleted-conversation"


async def test_a_parked_spawn_stores_the_pinned_parent(monkeypatch: pytest.MonkeyPatch) -> None:
    from precursor.backend.services import approvals as approval_service
    from precursor.backend.services.approvals import ApprovalGate
    from precursor.backend.services.turn_engine import ApprovalsRequested

    row_id, public_id = await _conversation("chat")
    spawn = MCPToolDef(server="precursor", name="spawn_session", description="", input_schema={})
    active = SimpleNamespace(
        tools=[spawn], tool_to_server={"precursor__spawn_session": ("precursor", "spawn_session")}
    )
    provider = _Provider([_call("precursor__spawn_session", {"parent_conversation_id": OTHER})])
    events = await _loop(
        provider,
        active=active,
        caller=("chat", row_id),
        gate=ApprovalGate(policy=approval_service.POLICY_MANUAL),
    )
    parked = events[-1]
    assert isinstance(parked, ApprovalsRequested)
    assert json.loads(parked.items[0].arguments)["parent_conversation_id"] == public_id


async def test_streamed_turns_name_their_conversation(stream: dict[str, Any]) -> None:  # noqa: F811
    await _frames("chat")
    assert stream["loop_kwargs"]["caller"] == ("chat", 5)


async def test_headless_turns_name_their_conversation(monkeypatch: pytest.MonkeyPatch) -> None:
    from precursor.backend.services import turn
    from tests.test_turn_engine_branches import _Manager

    row_id, _public_id = await _conversation("chat")
    seen: dict[str, Any] = {}

    async def loop(**kwargs: Any) -> Any:
        seen.update(kwargs)
        return
        yield

    monkeypatch.setattr(turn, "get_mcp_client_manager", _Manager)
    monkeypatch.setattr(turn, "run_tool_loop", loop)
    await turn.run_container_turn("chat", row_id, "hello")
    assert seen["caller"] == ("chat", row_id)

"""Approval policies for chat and topic tool calls.

A conversation runs under one of three policies (its own ``approval_policy``,
else the global ``topic_approval_policy`` / ``chat_approval_policy``):

* ``manual`` — every tool call waits for the user.
* ``balanced`` — read-only tools run; anything that may change data waits.
* ``autonomous`` — nothing is gated.

Rules (``services/approval_rules.py``) sit in front of the policy: an ``allow``
rule lets a matching call run, an ``ask`` rule makes it wait, whatever the policy.

Unless the policy is ``manual`` the model also gets a ``request_approval`` tool
to ask before an action it judges risky, whatever the tool's own annotations say.

A gated call *parks* the turn: the assistant row that carries it is saved, the
call becomes a ``tool_approvals`` row, and the loop stops. The row survives a
reload; once every approval is decided the resume endpoint runs the approved
calls, writes the tool results and lets the model continue.
"""

from __future__ import annotations

import json
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass, replace
from datetime import UTC
from typing import TYPE_CHECKING, Any, Literal, cast

from fastapi import HTTPException, status
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from precursor.backend.clock import utcnow
from precursor.backend.models import Chat, Message, MessageRole, Step, StepPlan, Topic
from precursor.backend.models.approval_rule import (
    RULE_ALLOW,
    RULE_SCOPE_CHAT,
    RULE_SCOPE_GLOBAL,
    RULE_SCOPE_TOPIC,
)
from precursor.backend.models.tool_approval import (
    APPROVAL_APPROVED,
    APPROVAL_CANCELLED,
    APPROVAL_DENIED,
    APPROVAL_KIND_INTENT,
    APPROVAL_KIND_TOOL,
    APPROVAL_PENDING,
    APPROVAL_SCOPE_CONVERSATION,
    APPROVAL_SCOPE_GLOBAL,
    APPROVAL_SCOPE_ONCE,
    ToolApproval,
)
from precursor.backend.services import approval_rules
from precursor.backend.services.app_settings import (
    CONVERSATION_APPROVAL_POLICIES,
    resolve_chat_approval_policy,
    resolve_topic_approval_policy,
)
from precursor.backend.services.canvases import conversation_public_id, is_conversation_id
from precursor.backend.services.llm.base import ToolDef
from precursor.backend.services.mcp.client import MCPToolDef
from precursor.backend.services.workspaces import CANVAS_WRITE_TOOLS, WORKSPACE_WRITE_TOOLS

if TYPE_CHECKING:
    from precursor.backend.schemas.approval import ApprovalPolicy

ContainerKind = Literal["topic", "chat"]

REQUEST_APPROVAL_TOOL = "request_approval"

POLICY_MANUAL = "manual"
POLICY_BALANCED = "balanced"
POLICY_AUTONOMOUS = "autonomous"
# Tools gate like ``balanced``; the difference is in step plans, which a model
# may draft and amend but only the user starts.
POLICY_PLAN = "plan"

# Built-in servers are audited by hand: the tools listed here change something
# (workspace files, notes, schedules, memories, state, outbound requests, shell);
# every other tool of that server only reads. A server missing from this table
# is third-party, so its own ``readOnlyHint`` decides and silence means "ask".
_BUILTIN_MUTATING: dict[str, frozenset[str]] = {
    "precursor": WORKSPACE_WRITE_TOOLS
    | frozenset(
        {
            "post_message",
            "append_note",
            "create_side_chat",
            "create_schedule",
            "set_schedule_enabled",
            "run_schedule_now",
            "set_reminder",
            "cancel_reminder",
            "store_memory",
            "update_memory",
            "state_set",
            "state_delete",
            "workflow_state_set",
            "workflow_state_delete",
            "create_step_plan",
            "amend_step_plan",
            "edit_step_plan",
            "run_step_plan",
            "pause_step_plan",
        }
    ),
    "fetch": frozenset({"http_request"}),
    "drawio": frozenset({"create_diagram", "write_diagram_xml"}),
    "cmd-runner": frozenset({"run_command", "run_script"}),
}

# Conversation planning is allowed in balanced/plan mode; reviewers don't get
# this exception, and each delegated step still uses the source's policy.
_PLAN_DELEGATION_TOOLS = frozenset(
    {"create_step_plan", "amend_step_plan", "run_step_plan", "pause_step_plan"}
)


def _canvas_elsewhere(own: str | None, server: str, raw_name: str, arguments: str) -> bool:
    """Whether a canvas write aims at another conversation than the gated one.

    Drawing in your own conversation runs under ``balanced``; replacing another
    conversation's canvas (an unattended turn steered by what it read) does not.
    """
    if server != "precursor" or raw_name not in CANVAS_WRITE_TOOLS:
        return False
    try:
        target = json.loads(arguments or "{}").get("conversation_id")
    except (ValueError, AttributeError):
        target = None
    target = target.strip().lower() if isinstance(target, str) else ""
    if not is_conversation_id(target):
        return False  # Names no conversation: the tool refuses it, no need to ask.
    return own is None or target != own.lower()


def is_read_only(server: str, raw_name: str, tool: MCPToolDef | None = None) -> bool:
    """Whether a call can't change anything, so ``balanced`` lets it through."""
    mutating = _BUILTIN_MUTATING.get(server)
    if mutating is not None:
        return raw_name not in mutating
    return tool is not None and tool.read_only is True


@dataclass(frozen=True, slots=True)
class GateDecision:
    """Whether a call waits (``reason`` set) and which rule, if any, decided it."""

    reason: str | None = None
    rule_id: int | None = None


@dataclass(frozen=True, slots=True)
class ApprovalGate:
    """What the tool loop consults before running each call."""

    policy: str = POLICY_AUTONOMOUS
    rules: tuple[approval_rules.CompiledRule, ...] = ()
    allow_plan_delegation: bool = True
    # The gated conversation's public id: a canvas write aimed elsewhere asks.
    conversation_id: str | None = None

    @property
    def offers_intent(self) -> bool:
        return self.policy != POLICY_MANUAL

    def check(
        self,
        qualified: str,
        server: str,
        raw_name: str,
        tool: MCPToolDef | None,
        arguments: str = "{}",
    ) -> GateDecision:
        """Decide one call: a matching rule first, then the policy."""
        rule = approval_rules.first_match(self.rules, server, raw_name, arguments)
        if rule is not None:
            if rule.effect == RULE_ALLOW:
                return GateDecision(None, rule.id)
            why = f" ({rule.note})" if rule.note else ""
            return GateDecision(f"An approval rule asks before this call{why}.", rule.id)
        if self.policy == POLICY_MANUAL:
            return GateDecision("Manual policy: every tool call needs your approval.")
        if (
            self.allow_plan_delegation
            and server == "precursor"
            and raw_name in _PLAN_DELEGATION_TOOLS
        ):
            return GateDecision()
        if self.policy not in (POLICY_BALANCED, POLICY_PLAN):
            return GateDecision()
        if _canvas_elsewhere(self.conversation_id, server, raw_name, arguments):
            return GateDecision(
                "This canvas belongs to another conversation, so this conversation's policy asks first."
            )
        if not is_read_only(server, raw_name, tool):
            return GateDecision("This tool may change data, so the balanced policy asks first.")
        return GateDecision()

    def reason_for(
        self,
        qualified: str,
        server: str,
        raw_name: str,
        tool: MCPToolDef | None,
        arguments: str = "{}",
    ) -> str | None:
        """Why this call must wait for the user, or ``None`` to run it now."""
        return self.check(qualified, server, raw_name, tool, arguments).reason


REQUEST_APPROVAL_DEF = ToolDef(
    name=REQUEST_APPROVAL_TOOL,
    description=(
        "Ask the user for permission before you do something risky, then wait for "
        "the answer. Use it before an action that is hard to undo, deletes or "
        "overwrites data, sends something to other people, spends money, or goes "
        "beyond what the user asked for. Do not use it for ordinary reads."
    ),
    parameters={
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "description": "What you are about to do, in one sentence.",
            },
            "reason": {"type": "string", "description": "Why it is needed."},
            "risk": {
                "type": "string",
                "enum": ["low", "medium", "high"],
                "description": "How much harm it could do if it is wrong.",
            },
        },
        "required": ["action"],
    },
)

APPROVAL_PROMPT = (
    "Approvals: you have a `request_approval` tool. Call it before any step that "
    "is destructive, irreversible, leaves this conversation (messages, requests "
    "or commands that affect others), or exceeds what the user asked. State the "
    "action and why. Continue only if the answer says it was approved; if it was "
    "denied, do not do it and do not retry it unless the user asks."
)

STOPPED_BY_USER_MOVE_ON = "Not run: the user moved on before approving this action."


def intent_result(approval: ToolApproval) -> str:
    """The tool result a decided ``request_approval`` hands back to the model."""
    if approval.status == APPROVAL_APPROVED:
        return "The user approved this. Proceed."
    if approval.status == APPROVAL_DENIED:
        note = f" Their note: {approval.feedback.strip()}" if approval.feedback else ""
        return f"The user denied this.{note} Do not do it, and do not retry it unless asked."
    return STOPPED_BY_USER_MOVE_ON


def denied_tool_result(approval: ToolApproval) -> str:
    """The tool result for a gated call that was denied or abandoned."""
    if approval.status == APPROVAL_DENIED:
        note = f" Their note: {approval.feedback.strip()}" if approval.feedback else ""
        return (
            f"The user denied this call to '{approval.tool_name}'.{note} "
            "Do not retry it unless the user asks."
        )
    return STOPPED_BY_USER_MOVE_ON


def _container_fk(kind: ContainerKind) -> InstrumentedAttribute[int | None]:
    return ToolApproval.topic_id if kind == "topic" else ToolApproval.chat_id


def _owner(kind: ContainerKind, container_id: int) -> dict[str, int]:
    return {"topic_id": container_id} if kind == "topic" else {"chat_id": container_id}


# -- Policy ----------------------------------------------------------------


async def delegated_chat_plan(
    session: AsyncSession, chat: Chat
) -> tuple[StepPlan, ApprovalPolicy] | None:
    """The delegated plan and its inherited policy, if this is a plan discussion."""
    plan_id = chat.step_plan_id
    if chat.step_id is not None:
        step = await session.get(Step, chat.step_id)
        if step is None:
            raise HTTPException(status.HTTP_409_CONFLICT, "The discussion's step no longer exists.")
        plan_id = step.plan_id
    if plan_id is None:
        return None
    plan = await session.get(StepPlan, plan_id)
    if plan is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "The discussion's plan no longer exists.")
    if plan.delegation_policy is None:
        return None
    if plan.delegation_policy not in CONVERSATION_APPROVAL_POLICIES:
        raise HTTPException(status.HTTP_409_CONFLICT, "The plan's approval policy is invalid.")
    return plan, cast("ApprovalPolicy", plan.delegation_policy)


async def resolve_policy(
    session: AsyncSession, *, topic_id: int | None = None, chat_id: int | None = None
) -> str:
    """The conversation's own policy, its delegated plan's policy, or the global default."""
    own: str | None = None
    chat: Chat | None = None
    if topic_id is not None:
        topic = await session.get(Topic, topic_id)
        own = topic.approval_policy if topic else None
    elif chat_id is not None:
        chat = await session.get(Chat, chat_id)
        own = chat.approval_policy if chat else None
    if own in CONVERSATION_APPROVAL_POLICIES:
        return own
    if chat_id is not None:
        delegated = await delegated_chat_plan(session, chat) if chat else None
        if delegated is not None:
            return delegated[1]
        return await resolve_chat_approval_policy(session)
    return await resolve_topic_approval_policy(session)


async def build_gate(session: AsyncSession, kind: ContainerKind, container_id: int) -> ApprovalGate:
    """The gate for a conversation's next turn (its policy plus the rules that apply)."""
    policy = await resolve_policy(session, **_owner(kind, container_id))
    rules = await approval_rules.load_for_conversation(session, kind, container_id)
    if kind == "chat":
        chat = await session.get(Chat, container_id)
        delegated = await delegated_chat_plan(session, chat) if chat else None
        if delegated is not None:
            plan, _ = delegated
            source: tuple[ContainerKind, int] | None = None
            if plan.source_topic_id is not None:
                source = ("topic", plan.source_topic_id)
            elif plan.source_chat_id is not None:
                source = ("chat", plan.source_chat_id)
            if source is not None:
                inherited = await approval_rules.load_for_conversation(session, *source)
                own_rules = (rule for rule in rules if rule.rank == 0)
                rules = (*own_rules, *(replace(rule, rank=rule.rank + 1) for rule in inherited))
    own_id = await conversation_public_id(session, kind, container_id)
    return ApprovalGate(policy=policy, rules=rules, conversation_id=own_id)


# -- Persistence -----------------------------------------------------------


@dataclass(slots=True)
class PendingCall:
    """A call the loop parked instead of running."""

    call_id: str
    tool_name: str
    server: str
    raw_tool: str
    arguments: str
    kind: str
    reason: str | None = None


def intent_pending(call_id: str, arguments: str) -> PendingCall:
    """Build the pending entry for a model-issued ``request_approval``."""
    try:
        parsed = json.loads(arguments or "{}")
    except json.JSONDecodeError:
        parsed = {}
    if not isinstance(parsed, dict):
        parsed = {}
    reason = parsed.get("reason")
    return PendingCall(
        call_id=call_id,
        tool_name=REQUEST_APPROVAL_TOOL,
        server="",
        raw_tool=REQUEST_APPROVAL_TOOL,
        arguments=arguments or "{}",
        kind=APPROVAL_KIND_INTENT,
        reason=reason if isinstance(reason, str) and reason.strip() else None,
    )


async def record_pending(
    session: AsyncSession,
    kind: ContainerKind,
    container_id: int,
    assistant_message_id: int | None,
    calls: Iterable[PendingCall],
    *,
    source_message_id: int | None = None,
    precursor_tools: Collection[str] | None = None,
) -> list[ToolApproval]:
    """Park ``calls``; ``precursor_tools`` is what the parking turn kept of Precursor's
    own server (``None``: all of it), so a headless resume keeps the same (#677)."""
    from precursor.backend.services.headless_tools import SESSION_TOOLS  # deferred: a cycle

    session_tools = precursor_tools is None or set(precursor_tools) >= SESSION_TOOLS
    rows = [
        ToolApproval(
            assistant_message_id=assistant_message_id,
            source_message_id=source_message_id,
            session_tools=session_tools,
            tool_call_id=c.call_id,
            tool_name=c.tool_name,
            server=c.server,
            raw_tool=c.raw_tool,
            arguments=c.arguments,
            kind=c.kind,
            reason=c.reason,
            status=APPROVAL_PENDING,
            scope=APPROVAL_SCOPE_ONCE,
            executed=False,
            **_owner(kind, container_id),
        )
        for c in calls
    ]
    session.add_all(rows)
    await session.commit()
    for row in rows:
        await session.refresh(row)
    return rows


async def list_approvals(
    session: AsyncSession, kind: ContainerKind, container_id: int, *, open_only: bool = True
) -> list[ToolApproval]:
    """A conversation's approvals, oldest first; ``open_only`` skips executed ones."""
    stmt = select(ToolApproval).where(_container_fk(kind) == container_id)
    if open_only:
        stmt = stmt.where(ToolApproval.executed.is_(False))
    rows = await session.execute(stmt.order_by(ToolApproval.id))
    return list(rows.scalars().all())


async def decide(
    session: AsyncSession,
    kind: ContainerKind,
    container_id: int,
    approval_id: int,
    *,
    approve: bool,
    scope: str = APPROVAL_SCOPE_ONCE,
    arg_match: Sequence[Any] | None = None,
    feedback: str | None = None,
) -> ToolApproval:
    """Record the user's answer to one pending approval.

    Approving with a ``conversation`` or ``global`` scope also saves an allow rule
    for the tool, so later calls skip the card.
    """
    row = await session.get(ToolApproval, approval_id)
    owner = None if row is None else (row.topic_id if kind == "topic" else row.chat_id)
    if row is None or owner != container_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Approval not found")
    if row.status != APPROVAL_PENDING:
        raise HTTPException(status.HTTP_409_CONFLICT, "This approval was already decided")
    standing = (
        approve
        and row.kind == APPROVAL_KIND_TOOL
        and row.server != ""
        and row.raw_tool != ""
        and scope in (APPROVAL_SCOPE_CONVERSATION, APPROVAL_SCOPE_GLOBAL)
    )
    clauses = tuple(approval_rules.ArgClause(c.arg, c.op, c.value) for c in (arg_match or ()))
    if standing:
        # A rule that would not cover the very call being approved is a mistake.
        arguments = approval_rules.parse_arguments(row.arguments)
        if not all(c.matches(arguments) for c in clauses):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                "The rule's argument conditions don't match this call",
            )
    row.status = APPROVAL_APPROVED if approve else APPROVAL_DENIED
    # "Always allow" only makes sense for a real tool; an intent is per-action.
    row.scope = scope if standing else APPROVAL_SCOPE_ONCE
    row.feedback = (feedback or "").strip() or None
    row.decided_at = utcnow()
    await session.commit()
    await session.refresh(row)
    if standing:
        is_global = scope == APPROVAL_SCOPE_GLOBAL
        await approval_rules.create_rule(
            session,
            effect=RULE_ALLOW,
            server=approval_rules.glob_escape(row.server),
            tool=approval_rules.glob_escape(row.raw_tool),
            clauses=clauses,
            scope=RULE_SCOPE_GLOBAL
            if is_global
            else (RULE_SCOPE_TOPIC if kind == "topic" else RULE_SCOPE_CHAT),
            topic_id=None if is_global or kind != "topic" else container_id,
            chat_id=None if is_global or kind != "chat" else container_id,
            created_from_approval_id=row.id,
        )
    return row


async def decided_unexecuted(
    session: AsyncSession, kind: ContainerKind, container_id: int
) -> tuple[list[ToolApproval], int]:
    """Decided calls whose tool rows are still unwritten, plus how many still wait."""
    rows = await list_approvals(session, kind, container_id)
    waiting = sum(1 for r in rows if r.status == APPROVAL_PENDING)
    return [r for r in rows if r.status != APPROVAL_PENDING], waiting


async def mark_executed(approval_id: int) -> None:
    from precursor.backend.db import SessionLocal

    async with SessionLocal() as ws:
        row = await ws.get(ToolApproval, approval_id)
        if row is not None:
            row.executed = True
            await ws.commit()


async def pending_counts(
    session: AsyncSession, kind: ContainerKind, container_ids: Sequence[int] | None = None
) -> dict[int, int]:
    """Map container id -> approvals still waiting on the user."""
    fk = _container_fk(kind)
    stmt = (
        select(fk, func.count(ToolApproval.id))
        .where(fk.is_not(None), ToolApproval.status == APPROVAL_PENDING)
        .group_by(fk)
    )
    if container_ids is not None:
        stmt = stmt.where(fk.in_(container_ids))
    return {
        row[0]: int(row[1]) for row in (await session.execute(stmt)).all() if row[0] is not None
    }


async def abandon_open(
    session: AsyncSession, kind: ContainerKind, container_id: int, *, commit: bool = True
) -> int:
    """Settle every unexecuted approval so the transcript stays well-formed.

    Called when the user moves on (sends a new message, rewinds): each open call
    gets a "not run" tool row right after its assistant turn, which hydration
    needs to keep that turn instead of dropping it as an orphan. Returns how
    many were settled. ``commit=False`` leaves it to the caller's transaction.
    """
    rows = await list_approvals(session, kind, container_id)
    if not rows:
        return 0
    for row in rows:
        if row.status == APPROVAL_PENDING:
            row.status = APPROVAL_CANCELLED
            row.decided_at = utcnow()
        meta = {
            "tool_call_id": row.tool_call_id,
            "name": row.tool_name,
            "arguments": row.arguments,
            "is_error": True,
        }
        session.add(
            Message(
                role=MessageRole.TOOL,
                content=(
                    intent_result(row)
                    if row.kind == APPROVAL_KIND_INTENT
                    else denied_tool_result(row)
                ),
                tool_calls=json.dumps(meta),
                **_owner(kind, container_id),
            )
        )
        row.executed = True
    if commit:
        await session.commit()
    else:
        await session.flush()
    return len(rows)


async def delete_for_container(
    session: AsyncSession, kind: ContainerKind, container_id: int
) -> None:
    """Drop a conversation's approvals (SQLite doesn't enforce the cascade)."""
    await session.execute(delete(ToolApproval).where(_container_fk(kind) == container_id))


async def delete_after(
    session: AsyncSession, kind: ContainerKind, container_id: int, message_id: int
) -> None:
    """Drop approvals raised by assistant rows newer than ``message_id``."""
    await session.execute(
        delete(ToolApproval).where(
            _container_fk(kind) == container_id, ToolApproval.assistant_message_id > message_id
        )
    )


async def delete_for_messages(session: AsyncSession, message_ids: Any) -> None:
    """Drop approvals raised by these assistant rows (ids or a ``select`` of ids)."""
    await session.execute(
        delete(ToolApproval).where(ToolApproval.assistant_message_id.in_(message_ids))
    )


def serialize(row: ToolApproval) -> dict[str, Any]:
    """The JSON shape the SSE ``approval_required`` event and the API share."""
    return {
        "id": row.id,
        "topic_id": row.topic_id,
        "chat_id": row.chat_id,
        "assistant_message_id": row.assistant_message_id,
        "tool_call_id": row.tool_call_id,
        "tool_name": row.tool_name,
        "server": row.server,
        "raw_tool": row.raw_tool,
        "arguments": row.arguments,
        "kind": row.kind,
        "reason": row.reason,
        "status": row.status,
        "scope": row.scope,
        "feedback": row.feedback,
        "executed": row.executed,
        "created_at": row.created_at.isoformat() if row.created_at else None,
        "decided_at": row.decided_at.isoformat() if row.decided_at else None,
        "expires_at": row.expires_at.replace(tzinfo=row.expires_at.tzinfo or UTC).isoformat()
        if row.expires_at
        else None,
    }

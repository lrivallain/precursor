"""Agent session schemas — Agents mode (Copilot SDK) request/response models."""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from precursor.backend.schemas.agent_schedule import AgentScheduleSummary
from precursor.backend.schemas.definitions_api import DefinitionSource
from precursor.backend.schemas.schedule import UtcDateTime

ContainerKind = Literal["topic", "chat"]
AgentApprovalPolicy = Literal["manual", "balanced", "autonomous"]
AgentStatus = Literal[
    "pending",
    "waiting",
    "running",
    "idle",
    "needs_approval",
    "blocked",
    "completed",
    "failed",
    "cancelled",
    "interrupted",
]


class AgentPendingPermission(BaseModel):
    """The oldest unresolved permission request blocking a live agent.

    Lets the dashboard surface an out-of-band "agent is waiting" signal that
    deep-links straight to the parked approval card (by ``request_id``).
    """

    request_id: str | None = None
    title: str | None = None
    # The full request payload (command / path / url / diff / …), so a surface
    # that isn't the agent timeline can render the decision card without
    # replaying the event stream to find it.
    data: dict[str, Any] | None = None


AgentRunTrigger = Literal[
    "manual",
    "workflow",
    "schedule",
    "webhook",
    "fleet",
    "retry",
    "replay",
]


class AgentRunRead(BaseModel):
    """One execution of an agent.

    The agent row is the *definition* (title, task prompt, capability defaults);
    a run is a single execution of it. Two workflows driving the same agent get a
    run each, which is what keeps their status, capability snapshot, artifacts,
    token spend and SDK session from overwriting one another.
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    agent_id: int
    trigger: AgentRunTrigger
    status: AgentStatus
    # Which pipeline attempt drove this run, when a workflow did.
    workflow_run_id: int | None = None
    workflow_run_step_id: int | None = None
    active_prompt: str | None = None
    blocked_question: str | None = None
    result_summary: str | None = None
    error: str | None = None
    step_count: int = 0
    progress: int | None = None
    progress_label: str | None = None
    # Spend for *this execution only*, so a shared agent's per-step cost is
    # attributable. The agent's own totals stay cumulative for budgeting.
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    # The capability snapshot taken when the run opened. Editing the agent
    # mid-run must not change what the run is already executing with.
    model: str | None = None
    use_mcp: bool = True
    use_skills: bool = True
    use_memory: bool = True
    # The server allowlist this run executes under. Tri-state — null = every
    # enabled server, ``"a,b"`` = only those, ``""`` = none at all.
    mcp_servers: str | None = None
    approval_policy: AgentApprovalPolicy | None = None
    role: str | None = None
    # Files mode: the definition file this run was declared by, and its SHA-256
    # when the run opened.
    definition_path: str | None = None
    definition_hash: str | None = None
    started_at: UtcDateTime | None = None
    finished_at: UtcDateTime | None = None
    last_activity_at: UtcDateTime | None = None
    created_at: UtcDateTime
    updated_at: UtcDateTime


class AgentSessionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    public_id: str | None = None
    # Where it runs (#703): null on this gateway, else a satellite and a folder there.
    satellite: str | None = None
    satellite_folder: str | None = None
    title: str
    task_prompt: str
    active_prompt: str | None = None
    status: AgentStatus
    result_summary: str | None = None
    error: str | None = None
    model: str | None = None
    # --- Autonomy / mission state (see model docstrings) ---
    autonomy_enabled: bool = False
    max_steps: int = 12
    step_count: int = 0
    progress: int | None = None
    progress_label: str | None = None
    blocked_question: str | None = None
    # Per-agent approval-policy override; null = inherit the global default.
    approval_policy: AgentApprovalPolicy | None = None
    # --- Fleet governance / budgets / retry (see model docstrings) ---
    token_budget: int | None = None
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    max_retries: int = 0
    retry_count: int = 0
    next_retry_at: UtcDateTime | None = None
    blueprint_id: int | None = None
    finished_at: UtcDateTime | None = None
    topic_id: int | None = None
    chat_id: int | None = None
    role: str | None = None
    # True when the agent is a workflow step's private execution vessel rather
    # than a reusable unit (hidden from the Agents roster).
    inline: bool = False
    # What this agent may draw on (all default on).
    use_mcp: bool = True
    use_skills: bool = True
    use_memory: bool = True
    # Which MCP servers it may see, as a tri-state allowlist: null = every
    # enabled server (the default), ``"a,b"`` = only those, ``""`` = none at
    # all. Narrowing this is how a focused agent is kept off tools it should
    # never reach for; see ``parse_mcp_scope``.
    mcp_servers: str | None = None
    last_activity_at: UtcDateTime | None = None
    archived_at: UtcDateTime | None = None
    last_read_at: UtcDateTime | None = None
    # Number of assistant replies produced since the user last opened the
    # session (computed server-side; mirrors ChatRead.unread_count).
    unread_count: int = 0
    # How many live (non-archived) workflows use this agent. Agents are shared,
    # so the list surfaces this to warn that an edit ripples into pipelines.
    workflow_count: int = 0
    created_at: UtcDateTime
    updated_at: UtcDateTime
    # Recurrence config + run state when the agent re-runs on a cadence (null
    # when unscheduled). Eager-loaded by the agents router.
    schedule: AgentScheduleSummary | None = None
    # Live in-flight activity, derived from the manager's in-memory event cache
    # (null/0 when the session isn't running in-process). These power the
    # dashboard cockpit's "what is it doing right now" indicators and are not
    # persisted — they reflect the current turn only.
    active_tool: str | None = None
    # Distinct tool calls currently running for this agent — the "sub-agent
    # fan-out" cluster indicator (>1 means parallel work in flight).
    active_tool_count: int = 0
    # A one-line, plain-language hint of what the agent is doing right now,
    # distilled from its own in-flight commentary (null when idle / not live).
    active_narration: str | None = None
    # The tail of the thinking the model is streaming right now (null when it
    # isn't thinking) — the card previews its latest step.
    active_thinking: str | None = None
    pending_permission: AgentPendingPermission | None = None
    # --- Orchestration relations (eager-loaded by the router) ---
    # The execution currently driving this agent, if any. The execution columns
    # above mirror it so existing surfaces keep working; this is the authoritative
    # record and the handle for per-run artifacts, events and spend.
    current_run: AgentRunRead | None = None
    # Files mode only: which file declares this agent (null in database mode).
    definition: DefinitionSource | None = None
    # External webhook triggers registered on this agent.
    triggers: list[AgentTriggerRead] = []
    # Published blackboard outputs, newest first.
    artifacts: list[AgentArtifactRead] = []


class AgentTriggerRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    agent_id: int
    type: str
    token: str
    enabled: bool
    last_fired_at: UtcDateTime | None = None
    created_at: UtcDateTime


class AgentArtifactRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    agent_id: int
    # The execution that published this artifact (null for rows written before
    # runs existed, or attached out-of-band).
    agent_run_id: int | None = None
    key: str | None = None
    kind: str
    title: str
    content: str
    created_at: UtcDateTime
    updated_at: UtcDateTime


class AgentSessionCreate(BaseModel):
    """Start a new agent task. ``task`` is the initial instruction/objective."""

    task: str = Field(min_length=1)
    title: str | None = Field(default=None, max_length=200)
    model: str | None = None
    topic_id: int | None = None
    chat_id: int | None = None
    role: str | None = None
    # Restrict which MCP servers the new agent may see. Null (the default)
    # attaches every enabled server; ``"a,b"`` attaches only those; ``""``
    # attaches none. Not validated against the local registry — an unknown name
    # simply matches nothing, so a blueprint stays portable.
    mcp_servers: str | None = Field(default=None, max_length=400)
    # Opt the session into the autonomous goal loop (default off). ``max_steps``
    # bounds how many continuation steps it may take before pausing for a human.
    autonomy_enabled: bool = False
    max_steps: int = Field(default=12, ge=1, le=100)
    # Per-agent approval-policy override; null = inherit the global default.
    approval_policy: AgentApprovalPolicy | None = None
    # --- Fleet governance / retry (all optional; null = unset/ungoverned) ---
    token_budget: int | None = Field(default=None, ge=1)
    max_retries: int = Field(default=0, ge=0, le=10)
    # Stamp the new agent from this blueprint (fields below still override).
    blueprint_id: int | None = None
    # Run on a satellite, in this absolute folder there (#703); null = this gateway.
    satellite: str | None = Field(default=None, max_length=32)
    satellite_folder: str | None = Field(default=None, max_length=4096)

    def host(self) -> dict[str, str | None]:
        return {"satellite": self.satellite, "satellite_folder": self.satellite_folder}

    # Whether to launch immediately. ``False`` parks the agent in the ``waiting``
    # state until a trigger fires (a parent completing, a webhook, or a manual
    # "Start now") — letting you wire a fleet up front and arm it later.
    start: bool = True


class AgentSendRequest(BaseModel):
    """Send a follow-up message into a running/idle agent session."""

    message: str = Field(min_length=1)


class AgentUpdateRequest(BaseModel):
    """Rename an agent session and/or edit its task instructions.

    Both fields are optional so a caller can patch either independently (the
    Settings drawer sends ``title`` on rename and ``task`` when the instructions
    are edited). ``role`` reassigns the agent's Assistant Role.
    """

    title: str | None = Field(default=None, min_length=1, max_length=200)
    task: str | None = Field(default=None, min_length=1)
    role: str | None = None
    # Capability toggles — what the agent may draw on. Omit to leave unchanged.
    use_mcp: bool | None = None
    use_skills: bool | None = None
    use_memory: bool | None = None
    # Narrow (or widen) which MCP servers the agent may see. Tri-state, so
    # ``None`` is a *meaningful* value here — "every enabled server" — and the
    # router keys off ``model_fields_set`` to tell it apart from "leave
    # unchanged". ``""`` means no servers at all.
    mcp_servers: str | None = Field(default=None, max_length=400)
    # Toggle autonomy or retune the step budget after creation. Both optional so
    # the Settings drawer can patch either independently.
    autonomy_enabled: bool | None = None
    max_steps: int | None = Field(default=None, ge=1, le=100)
    # Change the per-agent approval policy. ``None`` is a *meaningful* value here
    # (inherit the global default), so the router keys off ``model_fields_set``
    # to tell "reset to inherit" apart from "leave unchanged".
    approval_policy: AgentApprovalPolicy | None = None
    # Retune governance after creation. ``token_budget=None`` is meaningful
    # (ungovern), so the router keys off ``model_fields_set``.
    token_budget: int | None = Field(default=None, ge=1)
    max_retries: int | None = Field(default=None, ge=0, le=10)


class AgentLinkRequest(BaseModel):
    """Attach or detach the session to a container. Both null = detach."""

    topic_id: int | None = None
    chat_id: int | None = None


class AgentPermissionDecision(BaseModel):
    """Resolve a pending permission request for an agent session."""

    request_id: str
    decision: Literal["approve-once", "approve-always", "deny"]


class AgentEvent(BaseModel):
    """A normalised event from the SDK session, shaped for the workflow UI.

    ``kind`` drives the step renderer (a tool call, reasoning, an assistant
    message, a permission request, etc.). The raw payload is preserved under
    ``data`` for renderers that want more detail.
    """

    kind: str
    text: str | None = None
    tool_name: str | None = None
    tool_status: str | None = None  # running | done | error
    request_id: str | None = None
    data: dict[str, Any] | None = None
    at: UtcDateTime | None = None
    # Which execution produced this event. The transcript is per *agent* and
    # spans every run, so without this a reusable agent driven by two workflows
    # at once renders one interleaved conversation (issue #242).
    agent_run_id: int | None = None
    # The SDK's id for a user prompt event: the boundary a rewind truncates
    # from. Only prompts carry it, and only those archived since rewind
    # shipped, so older turns stay navigation-only.
    event_id: str | None = None
    # Independent of the SDK's prompt-only rewind id; survives archive reloads.
    link_id: str | None = None


class AgentLiveThinking(BaseModel):
    """The model's thinking for the round in flight, as it streams.

    Streaming frames are never archived; once the round ends its complete
    ``reasoning`` event lands in the timeline and this goes away.
    """

    text: str
    # Still thinking: nothing of the answer or a tool call has streamed since.
    active: bool = True


class AgentEventPage(BaseModel):
    """One incremental read of an agent's transcript.

    The archived timeline is append-only, so a live reader only needs the events
    it hasn't seen: ``events`` is everything after the caller's ``after`` cursor,
    and ``cursor`` is what to send back next time. Without this the timeline
    re-downloaded its whole history on every ``agent.changed`` signal — a cost
    that grows with the run while being paid at token cadence.

    ``pending`` is the volatile tail of unresolved approval cards. Those are
    never archived and vanish as approvals are answered, so they sit outside the
    cursor and are replaced wholesale on every read rather than appended.

    ``thinking`` is the other volatile tail: the thinking the model is
    streaming right now, replaced on every read like ``pending``.

    ``reset`` means the cursor no longer addresses this transcript — it was
    cleared, rewound, pruned by retention, or belongs to a different run — and
    ``events`` is therefore a complete replacement rather than a delta.

    ``epoch`` names the archive the cursor counts into. A rewind truncates the
    archive, after which a position can point past or into a different tail;
    a reader sends its last ``epoch`` back and gets a reset when it moved.

    ``rewindable_run_ids`` are the runs whose prompts a rewind can cut: the
    agent's current run and any earlier run continuing the same SDK session
    (an edited task restarts on a new run but keeps the conversation). Empty
    while the current run is driven by a workflow.
    """

    events: list[AgentEvent] = []
    pending: list[AgentEvent] = []
    thinking: AgentLiveThinking | None = None
    cursor: int = 0
    reset: bool = False
    epoch: str = ""
    rewindable_run_ids: list[int] = []


AgentRewindMode = Literal["conversation", "conversation-and-files"]


class AgentRewindRequest(BaseModel):
    """Drop a prompt and everything after it from the agent's current run.

    ``event_id`` is the SDK id of the first prompt to drop (``AgentEvent.event_id``).
    Rewinding *to* a turn therefore sends the id of the prompt that follows it.
    """

    event_id: str = Field(min_length=1, max_length=64)
    # ``conversation-and-files`` also puts back the files the dropped turns
    # changed, from the SDK's file-change captures.
    mode: AgentRewindMode = "conversation"


class AgentRewindSkippedFile(BaseModel):
    """A captured file a rewind deliberately left as it is."""

    path: str
    # ``user-modified``: changed since the agent edited it. ``skipped-capture``:
    # the SDK never captured a restorable copy.
    reason: str


class AgentRewindResult(BaseModel):
    """What a rewind removed (and, in files mode, restored)."""

    # Transcript events dropped from Precursor's archive.
    events_removed: int
    # Events the SDK removed from its own session history, when it reports them.
    sdk_events_removed: int | None = None
    # The SDK outcome: ``success``, a cleanup warning after the cut landed, or
    # ``unconfirmed`` when the call failed but the session shows the cut landed
    # (its file report was lost).
    outcome: str = "success"
    restored_files: list[str] = []
    skipped_files: list[AgentRewindSkippedFile] = []


class AgentRewindFile(BaseModel):
    """A file a conversation-and-files rewind would put back."""

    path: str
    change_type: str  # created | modified | deleted
    lines_added: int = 0
    lines_removed: int = 0


class AgentRewindPreview(BaseModel):
    """What rewinding to ``event_id`` would do to the agent's files.

    ``file_tracking`` says whether the SDK session captured file changes from
    its first turn; without it only the conversation can be rewound.
    ``files_available`` is authoritative for offering file restore, and
    ``unavailable_reason`` explains a ``False`` (``file-change-tracking-disabled``,
    ``unsupported-remote-session``).
    """

    event_id: str
    file_tracking: bool = False
    files_available: bool = False
    unavailable_reason: str | None = None
    file_count: int = 0
    files: list[AgentRewindFile] = []


class AgentModelInfo(BaseModel):
    """A model available to the agents runtime (for the default-model picker)."""

    id: str
    name: str
    # Max input tokens the model accepts (``None`` when the runtime omits it).
    context_window: int | None = None
    # Reasoning-effort values this model accepts (empty when not reasoning-capable).
    supported_reasoning_efforts: list[str] = []


class AgentPermissionGrant(BaseModel):
    """An active "approve for session" grant, for the Settings security recap."""

    agent_id: int
    # Grants are held per execution, so two concurrent runs of a shared agent
    # never inherit each other's approvals.
    agent_run_id: int | None = None
    type: str
    title: str | None = None
    target: str | None = None
    at: UtcDateTime | None = None


# --- Blueprints (reusable agent templates) ---------------------------------
class AgentBlueprintRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    description: str | None = None
    task_prompt: str
    model: str | None = None
    role: str | None = None
    approval_policy: AgentApprovalPolicy | None = None
    autonomy_enabled: bool = False
    max_steps: int = 12
    token_budget: int | None = None
    max_retries: int = 0
    icon: str | None = None
    color: str | None = None
    created_at: UtcDateTime
    updated_at: UtcDateTime


class AgentBlueprintCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    task_prompt: str = Field(default="", max_length=20000)
    model: str | None = None
    role: str | None = None
    approval_policy: AgentApprovalPolicy | None = None
    autonomy_enabled: bool = False
    max_steps: int = Field(default=12, ge=1, le=100)
    token_budget: int | None = Field(default=None, ge=1)
    max_retries: int = Field(default=0, ge=0, le=10)
    icon: str | None = Field(default=None, max_length=40)
    color: str | None = Field(default=None, max_length=24)


class AgentBlueprintUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    description: str | None = Field(default=None, max_length=2000)
    task_prompt: str | None = Field(default=None, max_length=20000)
    model: str | None = None
    role: str | None = None
    approval_policy: AgentApprovalPolicy | None = None
    autonomy_enabled: bool | None = None
    max_steps: int | None = Field(default=None, ge=1, le=100)
    token_budget: int | None = Field(default=None, ge=1)
    max_retries: int | None = Field(default=None, ge=0, le=10)
    icon: str | None = Field(default=None, max_length=40)
    color: str | None = Field(default=None, max_length=24)


class AgentBlueprintInstantiate(BaseModel):
    """Spawn an agent from a blueprint. Optional overrides on top of it."""

    title: str | None = Field(default=None, max_length=200)
    task: str | None = Field(default=None, min_length=1)
    topic_id: int | None = None
    chat_id: int | None = None
    # Start it immediately (default) or leave it pending for manual start.
    start: bool = True


# --- Triggers / artifacts write models --------------------------------------


class AgentTriggerCreate(BaseModel):
    type: Literal["webhook"] = "webhook"
    enabled: bool = True


class AgentArtifactCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    content: str = Field(default="", max_length=100000)
    kind: Literal["text", "markdown", "json", "link"] = "text"
    key: str | None = Field(default=None, max_length=80)


# --- Unified inbox + aggregate observability --------------------------------
class AgentInboxItem(BaseModel):
    """One thing waiting on a human: a raised question or a permission gate."""

    agent_id: int
    title: str
    # "blocked" (agent raised a question), "needs_approval" (tool gate), or
    # "budget" (parked because it hit its token budget).
    kind: Literal["blocked", "needs_approval", "budget"]
    detail: str | None = None
    request_id: str | None = None
    at: UtcDateTime | None = None


class AgentStatusCount(BaseModel):
    status: AgentStatus
    count: int


class AgentProvisionJob(BaseModel):
    """An in-flight (or last finished) Copilot CLI provisioning attempt."""

    state: Literal["running", "succeeded", "failed"]
    detail: str
    # The failure as the SDK reported it, so the panel can show a real cause.
    error: str | None = None
    cli_path: str | None = None
    # True when the runtime came up in-process, so no restart is needed.
    runtime_started: bool = False
    started_at: float
    finished_at: float | None = None


class AgentRuntimeStatus(BaseModel):
    """Everything Settings → Agents needs to explain (and fix) the runtime.

    Deliberately answers "why not, and what can I do about it" rather than just
    "is it on": the panel hides its runtime-dependent controls behind this.
    """

    available: bool
    unavailable_reason: str | None = None
    # The manager's client actually came up in *this* process. Can be False even
    # when `available` is True (e.g. the client failed to start on a reload).
    runtime_started: bool = False
    # Why the client last failed to start, while it isn't running.
    start_error: str | None = None
    # The start failed because the CLI speaks an older protocol than the SDK:
    # installing the SDK's own CLI fixes it.
    cli_outdated: bool = False
    # The start failed because the `copilot` it ran is a launcher with no CLI
    # behind it: installing the SDK's own CLI fixes it too.
    cli_missing: bool = False
    sdk_installed: bool = True
    cli_path: str | None = None
    # Whether the panel can offer to download the CLI, and why not when it can't.
    can_install_cli: bool = False
    install_blocked_reason: str | None = None
    # Whether this instance can restart itself (a `--dev` stack cannot).
    can_restart: bool = False
    restart_blocked_reason: str | None = None
    # Whether any archived agent timeline survives on disk. Drives whether the
    # retention levers stay reachable with Agents mode off: the sweep keeps
    # pruning regardless, so hiding them while events exist would leave no way
    # to stop a background job quietly erasing that history.
    has_archived_events: bool = False
    job: AgentProvisionJob | None = None


class AgentMetrics(BaseModel):
    """Fleet-wide rollup for the dashboard header."""

    total: int
    active: int  # running + needs_approval
    waiting: int  # blocked + parked on budget (in the inbox)
    completed: int
    failed: int
    by_status: list[AgentStatusCount] = []
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    # Agents currently executing a turn out of the concurrency budget.
    running_now: int = 0
    max_concurrent: int = 0


# Resolve forward refs used by AgentSessionRead (sub-models defined below it).
AgentSessionRead.model_rebuild()


# An absolute path on a Mac, Linux or Windows machine (a drive or a UNC share):
# where an agent or a workflow step works on a satellite (#703).
ABSOLUTE_PATH = re.compile(r"^(/|[A-Za-z]:[\\/]|\\\\)")


class AgentHostUpdate(BaseModel):
    """Where an agent runs: ``satellite`` null for this gateway (#703)."""

    satellite: str | None = Field(default=None, pattern=r"^[a-z0-9][a-z0-9-]{0,31}$")
    folder: str | None = Field(default=None, max_length=4096)


class AgentHostRead(BaseModel):
    satellite: str | None = None
    folder: str | None = None

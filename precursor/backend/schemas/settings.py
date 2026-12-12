"""Application-settings schemas."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

from precursor.backend.schemas.model_fallback import ModelCategories, ModelCategoryId, ModelPreset

Theme = Literal["light", "dark", "system"]
# Reading font applied app-wide, incl. dyslexia/low-vision-friendly options —
# see frontend/src/lib/font.ts for the matching CSS class per id.
FontFamily = Literal["system", "opendyslexic", "atkinson-hyperlegible", "lexend"]
GitHubTokenSource = Literal["env", "gh-cli", "settings", "none"]
SpeechAuth = Literal["key", "azure_cli"]
# "stable" is the tagged releases, "nightly" the rolling build of main.
UpdateChannel = Literal["stable", "nightly"]


class SettingsPayload(BaseModel):
    """Partial update — every field is optional."""

    theme: Theme | None = None
    font_family: FontFamily | None = None
    llm_model: str | None = None
    llm_model_category: ModelCategoryId | None = None
    # Reasoning effort hint for reasoning-capable models: "" (auto/off — the
    # param is omitted), "low", "medium", or "high".
    llm_reasoning_effort: str | None = None
    # Active LLM provider id (see services/llm/registry.py).
    llm_provider: str | None = None
    model_fallbacks: ModelCategories | None = None
    # Per-provider config maps, e.g. {"azure_foundry": {"endpoint": ..., "key": ...}}.
    # Merged into the stored config; secret fields are accepted here but never
    # echoed back. An empty-string value clears that field.
    llm_providers: dict[str, dict[str, str]] | None = None
    github_repo: str | None = None
    # `gh` login whose token Precursor uses when several are signed in; "" goes
    # back to PRECURSOR_GITHUB_CLI_USER, then the CLI's active account.
    github_cli_account: str | None = None
    issue_context_ttl_minutes: int | None = None
    # When true, the per-conversation stats sidebar is rendered in the UI.
    # Token usage is collected and persisted regardless.
    show_chat_stats: bool | None = None
    # When true, the floating quick-actions launcher is shown on every screen.
    show_quick_actions: bool | None = None
    # How many in-app tabs keep their view mounted (older ones are discarded).
    tabs_max_mounted: int | None = Field(default=None, ge=1, le=30)
    # MCP sub-sessions: how deep a spawned conversation may spawn again, how many
    # children one parent may have running, how many run app-wide, and how many
    # turns one tree may start in all.
    sub_sessions_max_depth: int | None = Field(default=None, ge=1, le=5)
    sub_sessions_max_children: int | None = Field(default=None, ge=1, le=20)
    sub_sessions_max_running: int | None = Field(default=None, ge=1, le=20)
    sub_sessions_max_tree_turns: int | None = Field(default=None, ge=1, le=500)
    # When true, the SPA shows a browser notification on turn completion while
    # the window is unfocused (requires the user to grant browser permission).
    notifications_enabled: bool | None = None
    # When true, the SPA plays a short sound when a reply you asked for finishes.
    completion_sound_enabled: bool | None = None
    # Max tool-call iterations per user turn before the stream aborts.
    max_tool_rounds: int | None = None
    # Map of MCP server name -> enabled.    mcp_enabled: dict[str, bool] | None = None
    # Map of MCP server name -> attachment config (per-topic attachments are
    # stored separately, this map is the global registry of available servers).
    mcp_servers: dict[str, dict[str, Any]] | None = None
    # Stored as opaque tokens; the backend never returns these in responses.
    api_keys: dict[str, str] | None = None
    # App-level switch for the GitHub-issue association feature.
    issue_associations_enabled: bool | None = None
    # Azure AI Speech for the speech-to-text composer (key goes via api_keys as
    # `azure_speech_key`). Endpoint is the resource URL; language is BCP-47.
    azure_speech_endpoint: str | None = None
    azure_speech_language: str | None = None
    # "key" (subscription key) or "azure_cli" (the `az login` sign-in, in
    # `azure_speech_tenant` or the CLI's default tenant). The resource id is
    # discovered from the endpoint when blank.
    azure_speech_auth: SpeechAuth | None = None
    azure_speech_tenant: str | None = None
    azure_speech_resource_id: str | None = None
    # Live meeting assistant: enablement + model + reasoning effort (fast
    # analysis / Q&A).
    live_enabled: bool | None = None
    live_fast_model: str | None = None
    live_reasoning_effort: str | None = None
    # Auto-naming a placeholder-titled chat from its first message, and the
    # model that does it ("" falls back to the chat model).
    chat_autoname_enabled: bool | None = None
    mock_provider_enabled: bool | None = None
    chat_autoname_model: str | None = None
    # Map of Precursor capability section -> exposed over the built-in MCP server.
    mcp_expose: dict[str, bool] | None = None
    # Load MCP tool definitions on demand instead of sending all of them with
    # every request, and the servers whose tools are always sent regardless.
    mcp_defer_tools: bool | None = None
    mcp_always_load: dict[str, bool] | None = None
    # Serve the built-in 'precursor' MCP server over HTTP (localhost) too.
    mcp_http_enabled: bool | None = None
    plugin_install_enabled: bool | None = None
    # Serve the OpenAI-compatible endpoint (/api/openai/v1). Turning it on mints
    # the API key if there isn't one yet; the key itself isn't writable here.
    openai_proxy_enabled: bool | None = None
    # Precursor IQ: vectorise indexed passages (spends quota) with the embeddings
    # model/deployment of a provider ("" = the global default provider), and the
    # model that writes cited answers ("" = the chat model) on its own provider
    # ("" = the global default provider).
    iq_embeddings_enabled: bool | None = None
    iq_embedding_provider: str | None = None
    iq_embedding_model: str | None = None
    iq_ask_provider: str | None = None
    iq_ask_model: str | None = None
    # Entra tenant GUID for the Agent 365 MCP servers (the workiq-* family).
    workiq_tenant_id: str | None = None
    # Browser channel the built-in 'playwright' server drives (--browser).
    # "default" omits the flag entirely (escape hatch for builds without it).
    playwright_browser: str | None = None
    # Anonymous usage data (services/telemetry/): the daily heartbeat, and error
    # reports on top of it. Saving either records that the user has answered.
    telemetry_enabled: bool | None = None
    telemetry_errors_enabled: bool | None = None
    # --- System settings (env default + DB override) ---
    # Prompt budgeting.
    llm_max_input_tokens: int | None = None
    llm_max_tool_result_tokens: int | None = None
    # Large tool results older than this many user turns reach the model as a
    # short preview (0 = always send them in full).
    llm_tool_result_keep_turns: int | None = None
    # Extracted-text cap per document attachment, in characters.
    llm_max_attachment_chars: int | None = None
    # Scheduler (only the live-applicable timeout is editable).
    scheduled_run_timeout_seconds: int | None = None
    # Tool-result retention window in days (0 = keep forever / disabled). Also
    # clears the model's thinking on older assistant turns.
    tool_result_retention_days: int | None = None
    # Live transcript retention window in days (0 = keep forever). Deletes only
    # transcript segments of ended sessions; insights/notes/summary are kept.
    live_transcript_retention_days: int | None = None
    # Archived agent-timeline retention. The window prunes by age; the per-session
    # cap bounds a single long autonomous agent, which the window alone misses.
    agent_event_retention_days: int | None = None
    agent_event_max_per_session: int | None = None
    # Days after a workflow run finishes before its steps' archived input context
    # is cleared (0 = keep forever). Outputs, status and token counts are kept.
    workflow_step_retention_days: int | None = None
    # Command runner ("jail").
    cmd_runner_jail: bool | None = None
    cmd_runner_image: str | None = None
    cmd_runner_network: bool | None = None
    cmd_runner_timeout_seconds: int | None = None
    cmd_runner_max_output_bytes: int | None = None
    cmd_runner_memory: str | None = None
    cmd_runner_pids_limit: int | None = None
    cmd_runner_cpus: str | None = None
    # Agents mode (Copilot SDK). Opt-in; download/runtime gated by availability.
    agents_enabled: bool | None = None
    agents_default_model: str | None = None
    agents_model_category: ModelCategoryId | None = None
    agents_reasoning_effort: str | None = None
    agents_context_tier: str | None = None
    agents_file_change_tracking: bool | None = None
    agents_approval_policy: str | None = None
    topic_approval_policy: str | None = None
    chat_approval_policy: str | None = None
    scheduled_approval_timeout_minutes: int | None = None
    agents_system_prompt: str | None = None
    agents_watchdog_timeout_seconds: int | None = None
    # Workflows: seed values for a new workflow and its steps.
    workflows_default_use_mcp: bool | None = None
    workflows_default_use_skills: bool | None = None
    workflows_default_use_memory: bool | None = None
    workflows_default_step_timeout_seconds: int | None = None
    # Folder backup (services/backup.py) — copy the DB + blob store into a
    # user-picked directory (e.g. a OneDrive-synced folder) on a daily cadence.
    backup_enabled: bool | None = None
    backup_dir: str | None = None
    backup_retention: int | None = None
    backup_canvases: bool | None = None
    backup_local_workspaces: bool | None = None
    backup_max_file_mb: int | None = Field(default=None, ge=1, le=10240)


class SettingsRead(BaseModel):
    theme: Theme = "system"
    font_family: FontFamily = "system"
    # "" until resolved against the provider catalogue — no id is pinned here
    # because a literal is only correct until the provider retires it.
    llm_model: str = ""
    llm_model_category: ModelCategoryId | None = None
    llm_category_preset: ModelPreset | None = None
    # "" => auto/off (no reasoning_effort sent); otherwise low|medium|high.
    llm_reasoning_effort: str = ""
    github_repo: str = ""
    issue_context_ttl_minutes: int = 60
    show_chat_stats: bool = True
    show_quick_actions: bool = True
    tabs_max_mounted: int = 6
    sub_sessions_max_depth: int = 2
    sub_sessions_max_children: int = 5
    sub_sessions_max_running: int = 3
    sub_sessions_max_tree_turns: int = 30
    notifications_enabled: bool = False
    completion_sound_enabled: bool = False
    max_tool_rounds: int = 15
    mcp_enabled: dict[str, bool] = Field(default_factory=dict)
    mcp_servers: dict[str, dict[str, Any]] = Field(default_factory=dict)
    # Booleans only — actual values are write-only and never echoed.
    api_keys_present: dict[str, bool] = Field(default_factory=dict)
    # Where the effective GitHub token comes from. Lets the UI hide the token
    # input when the user is already signed in via `gh auth login`.
    github_token_source: GitHubTokenSource = "none"
    github_cli_account: str = ""
    issue_associations_enabled: bool = True
    # Active LLM provider id + per-provider public config (secrets redacted) and
    # a per-provider secret-presence map.
    llm_provider: str = "github_copilot"
    model_fallbacks: ModelCategories = Field(default_factory=ModelCategories)
    llm_providers: dict[str, dict[str, str]] = Field(default_factory=dict)
    llm_providers_present: dict[str, dict[str, bool]] = Field(default_factory=dict)
    # Azure AI Speech: configured endpoint + language (never echoes the key) and
    # a readiness flag the composer uses to choose the STT provider.
    azure_speech_endpoint: str = ""
    azure_speech_language: str = ""
    azure_speech_auth: SpeechAuth = "key"
    azure_speech_tenant: str = ""
    azure_speech_resource_id: str = ""
    stt_azure_ready: bool = False
    # Live meeting assistant: enablement + model + reasoning effort (fast
    # analysis / Q&A). Empty model resolves to the default chat model.
    live_enabled: bool = True
    live_fast_model: str = ""
    live_reasoning_effort: str = ""
    # Auto-naming a placeholder-titled chat from its first message. Empty model
    # resolves to the default chat model.
    chat_autoname_enabled: bool = True
    mock_provider_enabled: bool = True
    chat_autoname_model: str = ""
    # Which Precursor capability sections the built-in MCP server exposes.
    mcp_expose: dict[str, bool] = Field(default_factory=dict)
    # On-demand MCP tool loading (on by default) and per-server "always load" pins.
    mcp_defer_tools: bool = True
    mcp_always_load: dict[str, bool] = Field(default_factory=dict)
    # HTTP transport for the built-in 'precursor' MCP server.
    mcp_http_enabled: bool = False
    plugin_install_enabled: bool = False
    # Effective localhost endpoint URL, or null when the app isn't loopback-bound.
    mcp_http_url: str | None = None
    # True when the app is bound to a loopback host (HTTP transport is allowed).
    mcp_http_loopback_ok: bool = True
    # OpenAI-compatible endpoint: the switch, the base URL clients are pointed at,
    # and its API key. The key is returned in clear on purpose — Precursor runs
    # on a trusted host and the user must be able to paste it into more clients
    # later. "" until the endpoint is first enabled.
    openai_proxy_enabled: bool = False
    openai_proxy_url: str = ""
    openai_proxy_key: str = ""
    # Whether the active provider can back the endpoint, and why not.
    openai_proxy_available: bool = False
    openai_proxy_unavailable_reason: str | None = None
    # Precursor IQ (see SettingsPayload).
    iq_embeddings_enabled: bool = False
    iq_embedding_provider: str = ""
    iq_embedding_model: str = "text-embedding-3-small"
    iq_ask_provider: str = ""
    iq_ask_model: str = ""
    # Effective Entra tenant GUID used by the Agent 365 MCP servers ("" when unset).
    workiq_tenant_id: str = ""
    # True when the tenant above came from a signed-in token rather than config.
    workiq_tenant_discovered: bool = False
    # Effective browser channel the built-in 'playwright' server drives. "default"
    # means --browser is omitted so @playwright/mcp picks its own default.
    playwright_browser: str = "msedge"
    # Update preferences, shared by every instance and set in Precursor Manager
    # (services/update_prefs.py): read-only here. The channel is the saved one,
    # else the running build's.
    update_channel: UpdateChannel = "stable"
    update_checks_enabled: bool = True
    update_notifications_enabled: bool = False
    telemetry_enabled: bool = False
    telemetry_errors_enabled: bool = False
    # --- System settings (effective: env default with DB override applied) ---
    llm_max_input_tokens: int = 600_000
    llm_max_tool_result_tokens: int = 20_000
    llm_tool_result_keep_turns: int = 5
    llm_max_attachment_chars: int = 200_000
    scheduled_run_timeout_seconds: int = 600
    tool_result_retention_days: int = 0
    live_transcript_retention_days: int = 7
    agent_event_retention_days: int = 30
    agent_event_max_per_session: int = 2000
    workflow_step_retention_days: int = 30
    cmd_runner_jail: bool = True
    cmd_runner_image: str = "python:3.14-slim"
    cmd_runner_network: bool = False
    cmd_runner_timeout_seconds: int = 120
    cmd_runner_max_output_bytes: int = 100_000
    cmd_runner_memory: str = "512m"
    cmd_runner_pids_limit: int = 256
    cmd_runner_cpus: str = "1"
    # True when Docker is usable right now (informs the jail toggle in the UI).
    docker_available: bool = False
    # Agents mode (Copilot SDK): the enabled preference, whether the runtime is
    # usable right now, and the default model for new agent sessions.
    agents_enabled: bool = False
    agents_available: bool = False
    # Whether the agents manager actually started its runtime (SDK client +
    # watchdog) in this process. Distinct from ``agents_available``: a degraded
    # runtime reports available=True but started=False, meaning agents won't be
    # driven until a retried start (on the next turn) or a restart succeeds;
    # ``agents_runtime_error`` then says why it failed.
    agents_runtime_started: bool = False
    agents_unavailable_reason: str | None = None
    agents_runtime_error: str | None = None
    # "auto" lets the agent runtime pick a current model, matching
    # DEFAULT_AGENTS_MODEL — a pinned id would fail once the SDK rotates it out.
    agents_default_model: str = "auto"
    agents_model_category: ModelCategoryId | None = None
    # Reasoning effort + context tier applied to new agent sessions. "" effort
    # and "default" tier leave the SDK defaults unchanged.
    agents_reasoning_effort: str = ""
    agents_context_tier: str = "default"
    # Capture file changes in new agent sessions so a rewind can restore them.
    agents_file_change_tracking: bool = True
    # Default approval policy for agent actions: manual | balanced | autonomous.
    agents_approval_policy: str = "balanced"
    # Default approval policy for topic / chat tool calls: manual | balanced | autonomous.
    topic_approval_policy: str = "autonomous"
    chat_approval_policy: str = "autonomous"
    # Minutes a scheduled run waits on an approval before it is auto-denied; 0 waits forever.
    scheduled_approval_timeout_minutes: int = 60
    # Extra system-message preamble appended to every agent session.
    agents_system_prompt: str = ""
    # Minutes... seconds, actually: how long a running session may sit with no
    # new runtime events before the watchdog marks it interrupted (resumable).
    agents_watchdog_timeout_seconds: int = 600
    # Workflow defaults: what a new step may draw on, and the stall watchdog a
    # new workflow starts with (0 = off). All overridable per workflow/step.
    workflows_default_use_mcp: bool = True
    workflows_default_use_skills: bool = True
    workflows_default_use_memory: bool = True
    workflows_default_step_timeout_seconds: int = 0
    # Folder backup (services/backup.py): the enabled preference, target folder,
    # snapshot retention, and read-only last-run state for the UI.
    backup_enabled: bool = False
    backup_dir: str = ""
    backup_retention: int = 7
    backup_canvases: bool = True
    backup_local_workspaces: bool = True
    backup_max_file_mb: int = 50
    backup_last_run_at: str | None = None
    # "ok" | "error" | null (never run).
    backup_last_status: str | None = None
    backup_last_error: str | None = None
    # What the last run archived and skipped (files too large, ignored, folders that failed).
    backup_last_detail: str | None = None

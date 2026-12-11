# Architecture

Precursor is a single-process Python service that serves a JSON API and the
built React SPA from the same uvicorn worker. There is no Node.js runtime in
production. A small in-process scheduler and an in-process event bus run
alongside the request handlers.

```mermaid
flowchart LR
    subgraph Browser
      SPA[React SPA]
    end

    subgraph Process[uvicorn worker]
      FAPI[FastAPI app]
      DB[(SQLite / Postgres)]
      LLM["LLM provider<br/>(Copilot / GH Models / mock)"]
      SCHED["Scheduler<br/>(recurring topics + agents)"]
      BUS["Event bus<br/>(SSE pub/sub)"]
      MCPS["MCP server 'precursor'<br/>(stdio + HTTP /mcp)"]
      MCPC["MCP client manager<br/>(built-in + user tool servers)"]
      PLG[Plugin registry]
    end

    GH[GitHub REST API]
    WS["Workspaces<br/>(git clones / local dirs)"]
    JAIL["Docker jail<br/>(cmd-runner)"]
    EXT_MCP[External MCP servers]
    HOST["MCP hosts<br/>(VS Code, CLI agents)"]

    SPA -- "/api/*" --> FAPI
    SPA <-- "SSE /api/events" --- BUS
    FAPI --> DB
    FAPI --> LLM
    FAPI --> GH
    FAPI --> SCHED --> LLM
    FAPI --> MCPC --> EXT_MCP
    MCPC --> JAIL
    MCPC --> WS
    HOST --> MCPS --> DB
    PLG --> FAPI
```

## Process model

A single `uvicorn` worker hosts everything (`precursor/backend/main.py`):

- **FastAPI app** — JSON API under `/api/*`, the built SPA at `/`, and the MCP
  server's streamable-HTTP endpoint at `/mcp` (gated, loopback-only).
- **Scheduler** (`services/scheduler.py`) — an async ticker + bounded worker
  pool that runs due "scheduled" topics and scheduled agents; started/stopped in
  the app lifespan.
- **Event bus** (`services/events.py`) — in-process pub/sub so multiple browser
  windows stay in sync over a single SSE stream (`/api/events`). A contextvar
  carries the originating client id so a window suppresses its own echoes.
- **MCP session manager** — the `precursor` MCP server's HTTP transport task
  group, also started in the lifespan.

Version is CalVer, derived from git tags by hatch-vcs at build time and exposed
at `GET /api/version` (and `/api/health`). `GET /api/version/check` additionally
reports whether a newer build exists on the active channel — read-only, because
applying an update replaces the process serving the request.

### Supervised background instance

The uvicorn worker above is the whole app; everything here is *around* it, so
`uv run precursor` in a checkout is unaffected by any of it.

`precursor service` (`backend/service_cli.py`) manages that worker as a
detached background process, so Precursor can run without a terminal:

- **`backend/supervisor.py`** owns the lifecycle. It spawns the worker with
  `--strict-port`, records `pid`/`host`/`port`/`url`/`version` in
  `runtime.json` under the data dir, and derives everything else — `status`,
  `stop`, `restart`, the tray's state — from that file plus a liveness probe,
  so there is exactly one source of truth and no port to guess. Starting is
  idempotent; a state file whose process is gone is healed rather than trusted.
- **Who owns the process matters.** Once a login item is registered, the
  *service manager* supervises it: launchd's `KeepAlive` and systemd's
  `Restart=` both exist to undo a plain kill. So when a controllable unit is
  installed, `start`/`stop`/`restart` delegate to it (`launchctl bootstrap` /
  `bootout` / `kickstart -k`) instead of signalling the process. Doing it
  directly means the manager starts a replacement while the supervisor starts
  its own, and the two race for the port — one wins, the loser retries on a
  throttle forever. A Windows `Run` entry is only a command run at login, so it
  is not treated as a manager and the direct path still applies — with Windows
  equivalents for the POSIX primitives in `backend/winproc.py`: a hidden console
  and its own process group for the detached child (so its `git`/`gh` children
  never flash a window), Ctrl+Break for a graceful stop, and a Win32 liveness
  probe instead of spawning `tasklist` on every tray poll.
- **`working_dir()`** decides where the instance runs, which matters because a
  checkout's default database URL is *relative*: a source tree anchors at the
  repo root (same database as `uv run precursor`), an installed wheel at its
  data dir. `instance_settings()` resolves `.env` from there rather than from
  wherever the CLI was invoked, so the port doesn't depend on the caller's cwd.
- **`backend/autostart.py`** writes the login items — a launchd agent, a systemd
  *user* unit, or an `HKCU\…\Run` entry running `pythonw` (never the console
  script, whose window would stay on screen). Two units: the app and the tray,
  separately, because quitting the icon must not stop the app.
- **`backend/windows_updater.py`** finishes a self-update on Windows, where a
  running Precursor holds its own `uv tool` environment open and so can't be
  reinstalled in place. The caller stops the app and the tray, then hands the
  install to this stdlib-only script run by the *base* interpreter; it waits for
  the caller to exit, installs, and starts both again.
- **`backend/tray.py`** is a `pystray` menu-bar control behind the `tray` extra.
  It holds no state of its own: its menu opens Precursor Manager
  (`precursor manager`) and applies updates (`precursor service update`).
- **`services/updates.py`** detects how Precursor was installed (`source` vs
  `uv-tool`) and updates in place accordingly — `git pull` plus a plugin
  frontend rebuild, or a wheel reinstall.

## Request flow: discussion message links

The frontend resolves `/topics/id/<uuid>` and `/chats/id/<uuid>` through the
public-ID lookup APIs and retains `#message=<uuid>` when normalizing to the
readable address. `useMessageLink` coordinates cancellation, exact-row focus
and highlighting after `useWindowedMessages` has loaded the needed history.
Both chats and messages have immutable public UUIDs; numeric IDs remain the
pagination/edit cursors. The legacy `/t/<uuid>` route still resolves.

Agent links use `/agents/<uuid>#event=<link_id>`. `AgentView` reads all runs,
reveals folded or hidden messages, mounts the target and uses the shared jump
controller. The event's archived `link_id` is distinct from its prompt-only
SDK `event_id`; historical archive rows receive deterministic link identities
when hydrated. Unavailable messages show a notice rather than a different row.

Model history hydration carries links as internal metadata on linkable
user/assistant turns after the compaction boundary, without prefixing their
authored text or changing tool-call pairing. Skill prompt overrides retain
their reference. The shared turn engine supplies a separate system-context
index (the latest 50 non-empty messages, 240-character excerpts) and instructs
models to cite supplied URLs only when referring to earlier messages, using
descriptive Markdown links, never reference headers or fabricated IDs.

Agent SDK sessions use `on_user_prompt_submitted.additionalContext` for a fresh,
bounded reference index (50 messages, 240-character excerpts) from the current
execution only. This avoids changing the visible prompt or mixing concurrent
runs. Precursor MCP transcript tools expose the same instance-relative links.
Markdown message references navigate within the SPA and can jump again to an
already-open target without a reload.

## Request flow: streamed chat

1. `POST /api/topics/{topic_id}/messages/stream` with the user prompt.
2. `services/conversation_turn.py` persists the user `Message` (binding its
   attachments), snapshots history and resolves the turn's LLM/MCP settings; the
   router adds a system prompt that includes the linked GitHub issue body +
   most-recent comments + labels, plus any attached skills/memory.
   `services/conversation_llm.py` resolves a saved chat/topic selection first,
   otherwise global defaults. Provider, model/category, effort and budget are
   snapshotted together; catalogues are cached by provider. Explicit provider
   configuration errors fail visibly instead of substituting Mock.
3. Enabled MCP tool servers are opened for the turn; their tools are advertised
   to the provider. `services/turn_engine.run_tool_loop` runs a **tool loop**:
   stream text, collect tool calls, execute them, append `tool` results, call
   again — up to a configured max-rounds — until the model stops requesting
   tools. The turn runs in a background task (`services/turn_lifecycle.py`)
   that holds its own steering queue (`services/turn_steering.py`), named by the
   stream's first `turn` event: a message posted to `…/messages/steer` with that
   `turn_id` joins the next round, and one waiting when the model answers makes
   the loop carry on (if a round is left).
4. Each round is trimmed to a token budget (`services/context_budget.py`) so a
   few large tool results can't overflow the context window.
5. Text deltas and tool-call events stream to the browser over SSE.
6. On stream end (or user "stop"), the assistant turn is persisted using a
   **fresh DB session** (the request-scoped one may be closed by the time the
   generator finishes), each metered round is written to the usage ledger, and
   `message.changed` / `stream.ended` events publish.

Chats (`/api/chats/{id}/messages/stream`) take the same path. Scheduled topics
and MCP `post_message` run the *same* preparation, tool loop and persistence off
the request path via `services/turn.py`. The workspace's discussion panel is not
a separate engine: it renders a real chat or topic, so its turns take this same
path. The client adds `workspace_context {workspace_id, path}` to the stream
body while the conversation is viewed in a workspace, and the turn engine tells
the model which file is open.

**Artifacts.** `ConversationArtifact` (`models/conversation_artifact.py`) links a
chat or topic to a workspace file — many-to-many, stored as `(workspace_id,
path)`. `services/artifacts.py` records a link when a workspace *write* tool
succeeds (`persist_tool_result`; reads never attach), and the router exposes
`GET/POST/DELETE /api/{topics|chats}/{id}/artifacts` plus
`GET /api/workspaces/{id}/discussions?path=` for the "continue a discussion"
list.
Tool-less features that ask the model once (`/refine`, summaries, auto-naming,
…) don't take this path; they use `complete_once()` — see *One-shot calls*
under [LLM provider abstraction](#llm-provider-abstraction).

## Request flow: editable topic summary

`POST /api/topics/{id}/topic-summary/generate` snapshots the brief and gathers
bounded conversation, scratchpad and filename context, then releases the DB
connection before the model call. A compare-and-swap write rejects concurrent
changes (`409`) rather than overwriting user edits; user-owned briefs receive a
proposal. Reviews echo the returned content revision to bind their hunk indices
to the exact text shown. A `reviewed` index list applies only those decisions:
accepted changes update the brief, rejected changes are removed from the proposal, and
the remaining proposal is re-diffed against the new brief. Omitting that list
resolves the entire proposal. Manual edits invalidate previous proposals. Committed
changes emit `topic-summary.changed` to synchronize open windows and scheduled
updates without reloading chat. The linked GitHub issue's `/summary` endpoint
remains separate.

## Database

- Models live in `precursor/backend/models/`. Async SQLAlchemy 2 via
  `AsyncSession` (`db.py`).
- `Topic` — self-referencing tree (parent/children); `kind` is `standard`
  (the only kind — a topic is "scheduled" simply when it has a `TopicSchedule`).
- `Message` — per-topic, cascade delete; roles `user/assistant/system/tool`.
  Large `tool` results can be age-pruned in place (content replaced with a short
  placeholder past a configurable retention window; row + `tool_calls` metadata
  kept so history pairing survives) — see `services/tool_result_retention.py`.
- `TopicSchedule` — recurrence config + run state, one-to-one on **any** topic
  (interval, weekday mask, time-of-day, timezone, lease/status), holding the
  prompt sent each run. A topic with an enabled schedule runs on a cadence.
- `AgentSchedule` — the same recurrence + run state, one-to-one on an
  `AgentSession`, so an agent re-runs its task on a cadence.
- `Workspace` — a git clone or a local directory the assistant can browse/edit.
- `Skill` — enablement record for a file-backed prompt preset (`/name`
  invocation); content lives in a shared `SKILL.md` file (see Skills & memory).
- `Memory` — long-term notes injected into the system prompt.
- `Attachment` — file attachments bound to messages (images become vision
  content-parts; PDF/DOCX/PPTX and text/code files are text-extracted). Bytes are **not** stored in
  the DB: the row keeps only metadata plus a `sha256` pointer, and the content
  lives on disk as a content-addressed file under `settings.blobs_dir`
  (`.precursor/blobs/<aa>/<bb>/<sha256>`), so the database stays small. See
  `services/blob_store.py`; identical uploads dedupe automatically and a startup
  sweep (`gc_orphan_blobs`) reclaims unreferenced files.
- `MCPServer` — user-defined external MCP tool servers (transport, headers).
- `IssueContextCache` — cached GitHub issue summary/state/labels (TTL refresh).
- `AppSetting` — JSON key/value store for runtime-editable settings (theme,
  model, MCP toggles, `mcp_expose`, jail config, **secrets that are never echoed
  back** — only `*_present` booleans are returned).
- Schema is managed entirely by **Alembic**: `init_db` runs `alembic upgrade
  head` on startup, which both builds a fresh database from migrations and
  migrates an existing one (dev and prod alike — no `create_all`). Generate a
  migration from model changes with `make migration m="…"` (autogenerate). A
  database stamped at one of the revisions squashed into `0001_baseline` is
  auto-adopted to the current baseline on next startup (a version-row update
  only — no schema/data change). Any other unknown revision means a newer build
  migrated the database, so startup fails with `DatabaseNewerThanAppError` and
  writes nothing, rather than rewinding the version row.

Runtime settings are owned by the database: `services/app_settings.py` resolves
each one as "the `AppSetting` row if present and valid, clamped to a sane range,
else a factory default declared beside its `resolve_*` helper". Anything the
Settings panel can change has no `PRECURSOR_*` env twin — bar
`playwright_browser` and `workiq_tenant_id`, which `.env` may seed — and
`tests/test_settings_surface.py` pins that split. `.env` (`config.Settings`)
keeps only what must be known before the database exists.

## GitHub integration

`services/github_client.py` wraps just the endpoints the app needs (list/get
issues, list comments, list labels, create/update issue, post comment). Topic
context is rebuilt on every turn so changes to the linked issue propagate
instantly; the result is cached (`IssueContextCache`) with a TTL.

Auth resolves in `services/github_auth.py`, in order:

1. A token saved in the app settings (Settings → GitHub).
2. The **GitHub CLI** session (`gh auth token`) if signed in via `gh auth login`.

A token is never required to start: with neither source, the LLM falls back to
the mock provider. The resolved source is surfaced to the UI as
`settings | gh-cli | none` (tokens themselves are never returned).

## LLM provider abstraction

Chats and topics persist nullable, JSON-encoded `llm_selection` preferences.
Their shared turn and one-shot services use those preferences for replies,
retries, compaction, summaries, notes, naming and scheduled/MCP turns. Side chats
copy the override; promotion preserves it. `complete_once` has an explicit
`use_conversation_selection=False` opt-out for Live/IQ work attributed to a
conversation. Agents remain on the independent Copilot SDK, while the OpenAI relay continue using app defaults. Credentials stay in the existing
provider configuration map and never enter conversation read models.

`services/llm/base.py` defines a small protocol — two streaming methods
(plain text and a tool-capable event stream) plus `list_models()`:

```python
class LLMProvider(Protocol):
    name: str

    def stream_chat(self, *, model, messages) -> AsyncIterator[str]: ...
    def stream_chat_with_tools(self, *, model, messages, tools) -> AsyncIterator[ProviderEvent]: ...
    async def list_models(self) -> list[LLMModel]: ...
```

Providers are declared in `services/llm/registry.py` — each `ProviderSpec`
carries a label, its config fields (rendered in Settings; secrets redacted),
and a builder. `get_llm_provider(session)` reads the active provider id + its
config from the DB (Settings → Model) per request and constructs it, falling
back to the mock when credentials are missing. Shipped providers:

- `GitHubCopilotProvider` — **default**; the Copilot model catalogue (Claude,
  Gemini, GPT, …) via a `gho_*` token at `https://api.githubcopilot.com`. The
  catalogue straddles **two** API surfaces — `/chat/completions` and the
  Responses API — and a model served by one is refused by the other, so the
  provider reads each model's `supported_endpoints`, hides models neither
  endpoint can serve, and routes the rest accordingly. Models it hasn't seen
  are tried on `/chat/completions` and transparently retried on Responses if
  refused, so the common path never pays for a catalogue lookup. Copilot also
  serves a given model from only *part* of its fleet, so an identical request
  flips between `200` and `400 model_not_available_for_integrator`; that one
  code is retried while the stream is being opened (before any token is
  yielded) rather than surfaced as a failure.
- `AzureFoundryProvider` — Azure OpenAI / AI Foundry deployments via
  `AsyncAzureOpenAI` (endpoint + key + comma-separated deployment names).
  Its configured names populate the model picker without remote discovery;
  requests use the selected deployment, or the first configured name when
  no model is supplied.
- `OpenAICompatibleProvider` — OpenAI, Mistral, Hugging Face, Ollama, and any
  OpenAI-compatible gateway (base URL + key).
- `MockProvider` — deterministic streamed reply, used automatically when no
  credentials are available.

Shared OpenAI-compatible plumbing (message/tool translation, the tool-call
delta accumulator) lives in `services/llm/_openai_compat.py`; the Responses
translation — input items, flat tool schemas, and the event stream mapped back
onto the same four provider events — lives in `services/llm/_responses_compat.py`.
Adding a provider is one `ProviderSpec` in the registry plus an implementation
class.

**Serving the models outward.** The OpenAI-compatible endpoint
(`routers/openai_proxy.py` → `services/openai_proxy.py`, under `/api/openai/v1`)
lets outside OpenAI clients use the active provider. It is a pure relay: the
client's messages and function tools are translated into `ChatMessage` /
`ToolDef`, `stream_chat_with_tools` runs once (the client owns the tool loop),
and the provider events are rendered back as chat-completion chunks or a single
completion. Sampling options travel as the protocol's `request_options`, which
`_responses_compat.to_responses_options` respells for Responses-only models. The
first event is pulled before the response starts so a provider refusal is a real
HTTP error. It is opt-in (`openai_proxy_enabled`), needs the generated
`openai_proxy_key` as a bearer token, and only relays to providers whose
`ProviderSpec.openai_proxy` is set — never to the mock fallback.

**One-shot calls.** Features that ask the model once with no tools (the `/gh-*`
drafts, `/notes rephrase`, `/refine`, auto-naming, the issue and topic
summaries, the live recap, analysis and translation) go through
`services/llm/one_shot.complete_once()`. It resolves the provider and model,
commits the caller's session before the provider call so a slow model doesn't
hold a pooled connection, and writes the usage row in its own session with the
topic or chat it belongs to. Failures raise `LLMCallFailed`; if a router doesn't
catch it, `create_app` maps it to a `502`. Prompts, output clean-up and
fallbacks stay with each feature.

**Optional model alternatives.** `model_fallbacks` is an `AppSetting` holding
user-defined categories of ordered presets; each preset names its provider (or
`agents`), so categories can span providers. `services/model_fallbacks.py` matches the selected model,
effort and context to a category without guessing ambiguous assignments.
`get_llm_provider` decorates configured providers with
`services/llm/fallback.CategoryFallbackProvider`: missing catalogue ids or
recognised model/configuration rejections try same-category presets before
any event is yielded. Replacement history is re-budgeted and actual models
flow through final/tool turns and usage accounting. The SDK `ModelSelector`
applies the same policy at creation/model switch and on pre-output rejection
events; it keeps a per-live-session attempt set and suppresses a rejected
attempt's trailing idle while recovery is pending. Receipt of model output
or a permission/tool request closes the replay window. Saved pins stay intact.
The provider and SDK scopes deliberately do not share presets: chat uses a
token budget while SDK sessions use `default`/`long_context` tiers.

Preset-health indicators reread settings/readiness and provider/SDK catalogues,
never inference. Model API reads include the actual `catalog_provider`, so an
offline-mock fallback cannot validate the selected provider's presets. Local
checks flag missing/duplicate model configurations and advertised effort/window
mismatches; failed, empty and non-discoverable catalogues leave ids unverified.
Fetch generations discard obsolete provider responses without rewriting drafts.

Selected category intent lives in `llm_model_category` / `agents_model_category`
independently of manual model, effort and context defaults. Default conversation
and inherited one-shot/live calls pass it to the provider wrapper; SDK sessions
resolve it only when no explicit agent/run model is pinned. Ordered presets are
resolved at execution with their own configuration; the manual model is never
an initial category candidate. The tool loop keeps history for all candidate
budgets, and the wrapper trims each invocation. SDK live signatures track both
the requested category and actual applied model. Missing categories fail clearly,
and inference failures cannot turn a credential-less provider into mock success.
`llm_category_preset` is a read-only catalogue preview, not a persisted model pin.

## MCP

Precursor is *both* an MCP client and an MCP server, with working transports.

**As client** (`services/mcp/client.py`) — `MCPClientManager` holds a registry
of tool servers. Built-ins ship in-tree as stdio subprocesses or remote
streamable-HTTP: `github`, `workiq`, `fetch`, `cmd-runner`, and
`precursor` itself. Users add their own (`MCPServer` rows). Each server is
toggled in Settings (the `mcp_enabled` map); sessions are opened per chat turn
and their tools surfaced to the provider. A host-dependency *preflight* gates
enabling (e.g. `cmd-runner` needs Docker when its jail is on). `workiq` also has
a **preview** toggle (`mcp_workiq_preview`): off it runs the local stdio launcher
(read-only `ask`); on it switches to the hosted, OAuth-protected HTTP endpoint
(`https://workiq.svc.cloud.microsoft/mcp`) for the full read **and write**
surface. The OAuth browser flow is driven via the SDK's `OAuthClientProvider`
(`services/mcp/workiq_preview.py`), with tokens cached in `AppSetting`. Tokens
are refreshed silently when possible; background connects (catalog probes,
warm-pool workers, chat turns) use a *non-interactive* provider that never pops
a browser — when a full sign-in is required they fail fast with a `needs_auth`
state. The user restarts the browser flow on demand from Settings
(`POST /api/mcp/servers/workiq/reauthenticate`, single-flight guarded). The SPA
opens the sign-in in a **script-opened popup** (synchronously on click, so it
survives popup blockers) and navigates it to the authorization URL the backend
surfaces over the `/api/events` bus (`mcp.auth_url`); that popup's loopback
callback page can then close itself once auth completes. The backend only falls
back to opening the OS browser (`webbrowser.open`, leaving a tab the callback
can't close) when the SPA reports it had no popup (`use_popup` unset). The same
sign-in is surfaced *inline* in the main app (no Settings detour) by the global
`McpAuthBanner`: chat/topic/workspace turns hold and stream an `mcp_auth_required`
event from their pause-and-resume gate, and the Agents runtime emits the same
event (as a synthetic timeline entry) when it has to skip an enabled OAuth server
for lack of credentials. A scheduled `/guard` probe (`services/scheduled_commands.py`)
that finds its server parked in `needs_auth` does the same over the cross-window
bus (`mcp.auth_required`) — instead of failing open into a turn that would just
error — and skips the run with a durable transcript note until the user signs in.
The reauthenticate route also drops idle agent sessions so the next dispatch
rebuilds with the fresh token. On success it broadcasts a single
`mcp.auth_resolved` event over the same bus so *every other* window — which only
ever saw the `needs_auth` notice and never drove this sign-in — clears its stale
`McpAuthBanner` (and any "Signing in…" state) without a reload.

**As server** (`services/mcp/precursor_server.py`) — an `MCPServer` named
`precursor` exposing Precursor's own data: topics, messages, chats, agents, live
(meeting) sessions, cross-entity search, skills, memory (read + `memory_write` to
store/edit entries), `post_message` (runs a full turn), schedules, and reminders
(one-shot topic reminders). Search spans every surface (the same ⌘K engine) and
returns accessor hints so a caller can open a hit; chat/agent/live hits appear
only when their own section is also exposed. Every tool is gated by
a per-section `mcp_expose` toggle (default **off** — exposing conversation
history outbound is opt-in). Two transports, same tools:

- **stdio** — `python -m precursor.backend.services.mcp.precursor_server`; how a
  host like VS Code launches it as a subprocess.
- **HTTP** — mounted in-process at `/mcp` (streamable-http). Off by default,
  loopback-only, with a Host-header allowlist (DNS-rebinding protection) and no
  auth — so it never answers on a non-loopback bind.

`services/mcp/server.py` is the descriptor behind `GET /api/mcp/server/info`.

## Scheduler

`services/scheduler.py` drives recurring topics **and** scheduled agents: a
single async ticker enqueues due `TopicSchedule` *and* `AgentSchedule` rows
(tagged `(kind, id)`), a bounded worker pool runs each — topics via
`services/scheduled_commands.py` under a timeout, once the topic is free and
holding it for the whole run (`services/scheduled_turn.py`; a topic busy for the
whole timeout records the run `skipped`), agents by re-triggering the
agent's task — with DB row leasing for crash recovery. A topic or agent runs on
a cadence simply by having an enabled schedule row (edited from its settings
panel; `POST/PATCH/DELETE /api/topics/{id}/schedule` and the agent equivalent).
Recurrence supports interval, weekday mask, and daily time-of-day in a timezone
(`services/schedule_timing.py`).

A scheduled prompt that begins with a slash command (e.g. `/agent run the
tests`, `/gh-sync`) is dispatched to the command's backend action by
`services/scheduled_commands.py` — the same commands the chat composer offers on
the `topic` surface, plus user skills — instead of being sent to the LLM.
Anything else runs a normal generation turn via `services/turn.py` (the same
path as manual chat). Keep the dispatcher's `BUILTIN_TOPIC_COMMANDS` in sync
with the topic surface in `frontend/src/lib/commands.ts`.

A recurring `/agent <uuid> <follow-up>` nudges the *same* agent every run, so its
transcript — and the input tokens replayed each turn — grows without bound. Two
directives wipe the agent's context first while keeping the same uuid (so the
schedule keeps resolving), so each run starts from a clean transcript:

- `/agent <uuid> /clear <follow-up>` — reset, then send `<follow-up>`. Maps to
  `AgentManager.clear_session(..., keep_id=True)`, which deletes the SDK's
  on-disk session and reuses the id rather than minting a new one.
- `/agent <uuid> /run [extra]` — reset, then replay the agent's own
  `task_prompt` (+ optional one-off `[extra]`). This keeps the instructions in
  **one** place (the agent) instead of the schedule re-sending them every run;
  the recurring prompt shrinks to a tiny nudge. Maps to
  `AgentManager.rerun_task(...)`.

An agent can also carry its **own** recurrence via `AgentSchedule` (a one-to-one
row on `AgentSession`, edited from the agent's settings drawer). Each due tick
re-runs the agent's stored `task_prompt` directly — `clear_context` selects
`AgentManager.rerun_task(...)` (fresh transcript, same uuid) vs `send_message(...)`
(follow-up in the existing conversation). This is the first-class equivalent of a
scheduled topic that nudges `/agent <uuid> /run`, without a hosting topic. A run
is skipped (not failed) while the agent is mid-turn, archived, or task-less.

A scheduled prompt may also be prefixed with one or more `/guard` directives that
gate the whole run behind a cheap, deterministic MCP probe (no LLM, ~0 tokens):

```
/guard non-empty workiq fetch {"entityUrls": ["/me/mailFolders/<folder-id>/messages?$select=id&$top=1"]}
/agent <uuid> /run
```

`/guard <predicate> <server> <tool> [json-args]` calls a single MCP tool via the
chat-side `MCPClientManager` and classifies its result; `non-empty` runs only
when the probe returns rows, `empty` runs only when it returns none. When the
predicate isn't satisfied the run is skipped silently — no LLM turn, no chat
message — and just reschedules. This stops a poller (e.g. an inbox watcher) from
burning a full ~70K-token turn every tick only to find nothing to do.

Emptiness is read across common result shapes, including the WorkIQ/`fetch`
envelope `{"results": [{"data": {"value": [...]}, "statusCode": 200}]}` (the rows
live at `results[i].data`, not the top level). A malformed or failing guard
*fails open* (the run proceeds) so a typo or a transient MCP error can never
silently disable a schedule. A server that needs interactive sign-in is the one
exception: instead of failing open into a turn that would just error, the guard
surfaces a re-authenticate prompt (the `mcp.auth_required` bus event +
transcript note) and skips until the user signs in. An explicit **Run now**
(`POST /api/schedules/{topic_id}/run`) is a *forced* run: the scheduler flags the
topic so the guard still gates (an empty probe still skips) but records the skip
*visibly* — a manual trigger that finds no work says so instead of appearing to
do nothing, while an automatic tick stays silent to avoid posting every poll. See
`_evaluate_guards` in `services/scheduled_commands.py`.

## Workspaces

A `Workspace` is a git clone or a local directory the assistant can browse and
edit. `services/workspace_git.py` clones/pulls/commits (token injected at op
time, never stored on the row); `services/workspace_fs.py` does sandboxed file
ops — every path is routed through `safe_join`, which rejects traversal outside
the workspace root and blocks `.git`. The same sandbox backs the workspace tools of the `precursor`
MCP server so the assistant edits files within the jail.

## Command runner (jail)

`services/cmd_runner.py` + the `cmd-runner` MCP server execute bash/python/node
either inside a throwaway **Docker container** (the default "jail": bind-mounted
workdir, network off, cpu/memory/pid limits) or — when the jail is disabled —
directly on the host with full disk access (a loud, opt-in disclaimer). Enabling
the server preflights Docker availability against the effective jail setting.

## Skills & memory

- **Skills** (`Skill`, `routers/skills.py`, `services/skills.py`) — reusable
  prompt presets invoked as `/name` in chat; the SPA expands them inline. Content
  is stored as shared `<copilot_home>/skills/<name>/SKILL.md` files (YAML
  frontmatter `name`/`description` + markdown body = instructions), the same
  format the GitHub Copilot CLI uses, so skills are interoperable across tools.
  The skills dir is resolved like the CLI's home (`COPILOT_HOME` →
  `XDG_CONFIG_HOME/copilot` → `~/.copilot`), with a `PRECURSOR_SKILLS_DIR`
  override. The `skills` table is reduced to an enablement record: a discovered
  skill is disabled until opted in, and if its file is renamed or deleted the
  enablement row is dropped. Skills created before this model still live in the
  DB ("legacy"); they keep working and expose a **Migrate** action that writes
  the `SKILL.md` and keeps the row as an enablement record.
- **Memory** (`Memory`, `routers/memories.py`, `services/memories.py`) —
  long-term notes injected into the system prompt of topic chats, flat chats, and
  agent sessions so context persists across conversations. Editable from Settings,
  from chat via `/memory-store`, `/memory-list`, and `/memory-update`
  (store/update on the topic/chat/agent surfaces; `/memory-list` on topic/chat),
  or by the model itself through the `list_memories`/`store_memory`/`update_memory`
  MCP tools.
- **Agent state** (`AgentState`, `services/agent_state.py`, `/api/agents/{id}/state`)
  — an agent's *private* key/value scratchpad that survives re-runs, distinct from
  both of the neighbouring stores: `Memory` is global and always injected, while
  `AgentArtifact` is a published deliverable that `_clear_artifacts` wipes at the
  start of every fresh run. It's what a scheduled or webhook-triggered agent uses
  to remember a cursor between runs. Only the **key index** is injected into the
  agent's preamble; bodies are fetched on demand through the
  `state_list`/`state_get`/`state_set`/`state_delete` MCP tools, which resolve the
  calling agent from the `PRECURSOR_AGENT_ID` env the manager stamps into the
  first-party MCP subprocess.
- **Workflow state** (`WorkflowState`, `services/workflow_state.py`,
  `/api/workflows/{id}/state`) — the same idea one level up, scoped to the
  *pipeline* rather than an agent, because a `WorkflowStep` points at a **reusable**
  agent: a cursor written under the agent's scope would be shared with every other
  workflow using it, and an `inline` agent's scratchpad dies with its step. Steps
  read it through `{{state.<key>}}` placeholders substituted into
  `WorkflowStep.instructions` by `render_placeholders` (which also resolves
  `{{run.input}}` and `{{step.N.output}}`, each with an optional `| default`), and
  write it with the `workflow_state_*` MCP tools. Those resolve the owning workflow
  **per call** — the running workflow whose `current_step_id` points at the calling
  agent — rather than from the environment, since a shared agent's SDK session
  outlives any one run.

## SPA

- Vite + React 19 + Tailwind. Built to `frontend/dist`; in production FastAPI
  serves it from there, and the build is also **bundled inside the wheel**
  (`precursor/frontend_dist`) so an installed package is self-contained.
- All HTTP goes through `src/lib/api.ts`. Streaming chat uses a manual SSE
  reader (`src/lib/sse.ts`) because it POSTs a JSON body (not `EventSource`);
  cross-window sync uses the `/api/events` SSE stream.
- Theming via CSS variables (`light` / `dark` / `system`), toggled by adding
  `.dark` to `<html>`.
- The SPA fetches `/api/plugins` on boot — extensions describe themselves
  declaratively (kind + slot + config) and are rendered by renderers registered
  through `src/lib/plugins.ts`.

## Build, versioning & packaging

- **uv** is the toolchain (env, run, build, release); `pyproject.toml` is a uv
  project with a committed `uv.lock`.
- Version is **CalVer** (`YYYY.M.MICRO`) derived from git tags by **hatch-vcs**
  at build time — no literal to edit (`precursor.__version__`).
- A conditional build hook (`hatch_build.py`) bundles the built SPA into the
  wheel only for real (non-editable) builds, so `uv sync` / dev / CI never need
  a frontend build.
- CI (`.github/workflows/ci.yml`) runs ruff, mypy (strict), pytest, and the
  frontend typecheck+build on every PR, plus a fresh (unlocked) wheel install
  that runs the release smoke gate and `scripts/smoke_mcp.py`. A tag push (`v*`) triggers
  `release.yml`, which builds the wheel and publishes a GitHub Release. See
  [../RELEASING.md](../RELEASING.md).
- `nightly.yml` publishes a **rolling prerelease** after successful main-push CI:
  wheels plus a small `version.json` the update check reads in one request. It
  exists so tracking `main` doesn't require a source checkout — the wheel
  already carries the SPA, the docs and every plugin frontend, so there is
  nothing left for a user to build. The manifest is a contract between that
  workflow and `services/updates.py`, and `tests/test_nightly_manifest.py`
  runs the workflow's actual step against the actual parser so the two can't
  drift. Both automatic CI-completion runs and manual retries require green
  CI at the exact source SHA. Checkout, tag and manifest pin that SHA; main and
  CI are rechecked before publication to skip superseded commits. Publication
  is serialized without cancelling an in-progress replacement. Website
  deployment remains push-triggered and independent.

## Plugin contract

See [plugins.md](plugins.md).

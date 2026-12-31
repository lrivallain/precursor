---
title: API reference
---

# API reference

The JSON API lives under `/api/*`. The **OpenAPI schema is the authoritative
reference** for every route, parameter and payload; this page covers what the
schema doesn't say: conventions, behaviour, status codes and the event streams.

## Interactive docs (live instance)

| | |
| --- | --- |
| Swagger UI | [`/api/docs`](http://127.0.0.1:8000/api/docs) |
| ReDoc | [`/api/redoc`](http://127.0.0.1:8000/api/redoc) |
| OpenAPI JSON | [`/api/openapi.json`](http://127.0.0.1:8000/api/openapi.json) |

Adjust the port to your `--port`. The same schema generates the frontend's
`src/lib/generated/apiTypes.ts` (`make api-types`).

## Serving the docs in-app

FastAPI's docs sit under `/api/*` so that `/docs/` can serve this site in the
app (command palette → **Documentation**, About dialog).

| Mode | How `/docs/` is served |
| --- | --- |
| Wheel / `precursor` | pre-built with base `/docs/` (`make docs`), bundled in the wheel, served statically with VitePress clean URLs |
| `precursor --dev` | a live VitePress dev server on a hidden port, proxied by Vite; edits to `website/**` hot-reload |
| GitHub Pages | same source, base `/`, built by `pages.yml` |

## Conventions

- **No authentication.** Single-user app; keep it on loopback
  ([security model](/reference/architecture#security-deployment-model)).
- **Secrets are write-only**: reads return `*_present` booleans. Exception: the
  OpenAI-compatible endpoint's own key (`openai_proxy_key`).
- **Identifiers**: numeric `id`s are internal; topics, chats, messages and
  agents also carry an immutable UUID `public_id` used in links.
- **Status codes**: `404` unknown or wrong-container resource, `409` state
  conflict (a reply is generating, stale `revision` / `state_token`, archived
  plan, uncommitted git changes…), `422` validation, `502` the model or an
  upstream service failed. A `400` is a malformed path or name.
- **Roles** are addressed by name everywhere (`role` on topics, chats,
  workspaces, live sessions, agents, workflows; `default_role` on collections);
  an unknown name is `404`.

## Routers

| Area | Prefix | What it covers |
| --- | --- | --- |
| `topics` | `/api/topics` | CRUD, tree, read state, `by-slug/{slug}`, `by-public-id/{uuid}`; `?collection_id=` filters; `POST /{id}/archive?side_chats_too=true`. [Side chats](/features/chats#side-chats): `GET`/`POST /{id}/chats` (`{message_id?, quote?}`; `message_id` must be an assistant reply of that topic). |
| `topic-summary` | `/api/topics/{id}/topic-summary` | the [status brief](/features/topic-summary): `GET`/`PUT`/`DELETE`, `/visibility`, `/generate`, `/resolve`, `/items` ([details](#topic-summary)) |
| `collections` | `/api/collections` | [collections](/features/collections); `DELETE ?reassign_to=` re-homes topics |
| `chat` | `/api/{topics\|chats}/{id}/messages` | streaming and transcript operations ([details](#conversations)) |
| `chats` | `/api/chats` | quick and side chats ([details](#chats)) |
| `step-plans` | `/api/step-plans`, `/api/steps` | [Step by step](/features/step-by-step) ([details](#step-plans)) |
| `commands` | `/api/topics/{id}/commands` | composer [slash commands](/features/skills-memory) |
| `attachments` | `/api/attachments`, `/api/{topics\|chats}/{id}/…` | [attachments](/features/attachments) on a topic or chat |
| `settings` | `/api/settings` | runtime settings, provider and GitHub config ([model settings](#model-settings)); `POST /openai-proxy/key` rotates the relay key |
| `llm` | `/api/llm` | provider catalogue; `GET /models?provider=` lists a provider's models with `context_window`, `max_output_tokens`, `supported_reasoning_efforts`, `vision`, `catalog_provider` |
| `openai` | `/api/openai/v1` | [OpenAI-compatible endpoint](/features/openai-endpoint): `GET /models`, `GET /models/{id}`, `POST /chat/completions`. Needs `Authorization: Bearer <openai_proxy_key>`; `404` when off, `503` when the provider can't be relayed. |
| `me` | `/api/me` | GitHub identity (plus `proxy_user` from `X-Forwarded-User`, display only); `GET /copilot` for AI-credit usage (`null` without a token); `GET /github-accounts` lists the `gh` logins for the Settings account picker |
| `github` | `/api/github`, `/api/topics/{id}/issue` | issue/label/comment operations for topic linking |
| `github/projects` | `/api/github/projects` | [Kanban](/features/kanban) columns and cards; only with the `precursor-kanban` [plugin](/features/plugins) |
| `mcp` | `/api/mcp` | server registry, toggles, OAuth. User servers take `auth` (`none` \| `azure_cli` \| `oauth`), `auth_tenant`, `auth_resource`, and for `oauth` `oauth_client_id` (empty: the provider registers a client, RFC 7591), `oauth_client_secret` (write-only, ignored without a client ID: omitted keeps it, `""` clears it; read back as `oauth_client_secret_set`), `oauth_scopes`, `oauth_auth_params`, `oauth_authorization_server`, `oauth_credential` (`"auto"`, `"own"` or the id of the server whose sign-in it uses); every OAuth server's status carries `auth_family`, the sign-in it shares (servers with the same value sign in once between them); `GET /oauth/redirect-uri` is the URI to register with the provider; `POST /servers/detect-auth` `{url}` probes protected-resource metadata; `GET /auth/diagnostics` is the [sign-in trace](/features/mcp#when-a-sign-in-prompt-needs-explaining) (no token values) |
| `skills` / `memories` | `/api/skills`, `/api/memories` | skill enablement, long-term memory |
| `roles` | `/api/roles/{name}` | [roles](/features/skills-memory), case-insensitive. `PATCH` edits the prompt only (renaming → `400`; `default` can't be renamed or deleted). Delete clears the role everywhere, including definition files and run snapshots; an unsafe file edit → `409`. Not transactional across files and DB: retry after an I/O failure. |
| `…/schedule` | `/api/{topics\|agents}/{id}/schedule` | recurrence and **Run now**. `rules: [{interval_seconds, days_of_week, run_at_minute, timezone}]` replaces the [set](/features/scheduler#several-cadences-on-one-item); legacy flat fields patch the first rule. `next_run_at` is the earliest across rules. Topic schedules take `approval_timeout_minutes`. |
| `reminders` | `/api/reminders` | one-shot [reminders](/features/scheduler) |
| `wakeups` | `/api/wakeups` | [paused conversations](/features/scheduler#self-wakeups): `GET` lists them (`kind`: `topic` \| `chat` \| `agent`, `target_id`, `wake_at`, `prompt`, `reason`, `satellite`: the one it waits for, if any), `POST /{id}/wake` wakes one now, `DELETE /{id}` cancels it |
| `sessions` | `/api/sessions` | [sub-sessions](/features/mcp#sub-sessions) ([details](#sub-sessions)) |
| `agents` | `/api/agents` | [details](#agents) |
| `workflows` | `/api/workflows` | definitions, steps, `/run` `/pause` `/resume` `/cancel` `/retry`, traces, replay, approvals, state, schedules, public `POST /hooks/{token}`; see the [workflows API](/features/workflows/reference#api-surface) |
| `workspaces` | `/api/workspaces` | [details](#workspaces) |
| `live` | `/api/live` | [details](#live-sessions) |
| `stt` | `/api/stt` | short-lived Azure Speech tokens |
| `search` | `/api/search` | literal substring lookup; the ⌘K fallback when [IQ](/features/iq) is off |
| `iq` | `/api/iq` | [details](#precursor-iq) |
| `refine` | `/api/refine` | one-shot rephrasing for notes and composer |
| `stats` | `/api/stats` | usage rollups and footprint; [storage cleanup](/features/storage): `GET /cleanup` (dry run), `POST /cleanup/{key}`, `POST /compact` (`VACUUM`) |
| `transfer` | `/api/transfer` | [YAML export/import](/features/transfer): `GET /workflows/{id}`, `GET /agents/{id}`, `POST /preview`, `POST /import` (`replace` / `create` / `link` per agent) |
| `definitions` | `/api/definitions` | **WIP** [definition files](/features/definitions) ([details](#definitions)) |
| `plugins` | `/api/plugins` | [details](#plugins) |
| `telemetry` | `/api/telemetry` | [anonymous usage data](/features/telemetry): `GET` returns whether it can be sent, the user's answer and a preview of the heartbeat; the choice is saved with `PUT /api/settings` (`telemetry_enabled`, `telemetry_errors_enabled`) |
| `drawio` | `/api/drawio` | [draw.io editor](/features/workspaces#editing-diagrams): `GET /status`, `POST /install`; the editor itself is served at `/drawio/*` |

**Health and version**: `GET /api/health` (liveness + version), `GET /api/version`
(version, plus `instance_name`, `instance_label` (the name shown, `default`'s
label when it has one), `instance_color` and `instance_count`: which
[instance](/features/background-app#several-instances) serves the request),
`GET /api/version/check` (newer build on the active channel and install kind;
cached, `?force=true` re-asks GitHub; read-only, applying is
[`precursor service update`](/features/background-app#updating-in-place)).

Outside `/api/*`: the SPA (`/`), the docs (`/docs/`), MCP over HTTP (`/mcp`),
draw.io assets (`/drawio/*`) and raw workspace files:

::: warning Raw workspace files
`GET /raw/{slug}/{path}` serves a [workspace](/features/workspaces) file from
its working tree so HTML and relative links render. It is **read-only and
unauthenticated by design**: another reason to stay on loopback.
:::

## Conversations

Under `/api/topics/{id}/messages` and `/api/chats/{id}/messages`.

| Route | Behaviour |
| --- | --- |
| `POST …/stream` | streams a turn ([SSE events](#streamed-turn-events)). Optional `model` override within the conversation's provider; `workspace_context: {workspace_id, path?}` tells the model which file is open (not stored); `retry_message_id` replays a user turn, deleting everything after it (`400` wrong container, `404` unknown). `409` while another turn runs or is starting there (nothing is stored). |
| `POST …/steer` | `{content, turn_id}` hands a message to the running turn the stream's `turn` event named; the model reads it at its next round (after the round's tool results, or after its answer, which then carries on). Returns `{queued, steer_id}`; `queued: false` when that turn is not running, has ended or has no round left: send it with `…/stream` instead. Messages the turn never takes (stopped, failed, parked on approvals, round cap) are dropped. |
| `POST …/stopped` | records a stopped turn: `content` (text so far), `tool_call_ids` (unreturned calls of the last round), optional `reasoning`; at least one of the first two (`422`). Returns created rows, oldest first; tool rows carry `"stopped": true`. |
| `POST /api/topics/{id}/messages/headless` | `{content}` posts a user message and waits for its reply (the MCP `post_message` tool); local only. Returns `{reply, message_id, awaiting_approval}`; `409` while another turn runs there or when the user stops it, `504` past the scheduled run timeout, `502` when the turn itself fails (its error in `detail`). |
| `POST …/compact` | `{instructions?}` → a [compaction](/features/context-compression) `system` message (`kind: "compaction"`), `201`; deleting it undoes it; `409` while generating or nothing to compact |
| `GET …/context` | estimate of the next turn: `tokens`, `by_role`, `saved_by_hygiene`, compaction fields, `system_tokens`, `system_tools_tokens`, `mcp_tools_tokens` |
| `PATCH …/{message_id}` | `{content}` edits an assistant reply. First edit keeps `original_content`; `edited_at` set; saving the original text restores it. Non-assistant or empty → `422`. |
| `GET …/turns` | [timeline](/features/rewind) index, one entry per prompt (`message_id`, `last_message_id`, 200-char `prompt`, `reply`, `has_compaction`, `agent_session_id`) |
| `POST …/rewind` | `{from_message_id, through_message_id?}` deletes that turn and later rows up to `through`, attachments included; returns `{deleted}`; `422` if not a user prompt, `409` while generating |

Messages carry `kind` (`null` for ordinary rows; `step_user_request` /
`step_automation` for Step-by-Step drafting turns, `compaction`, `step_plan`,
…) and `public_id`. The SPA resolves
`/topics/id/{uuid}#message={message_uuid}` and `/chats/id/{uuid}#message=…`;
`/t/{uuid}` and readable routes still work.

**Elicitations** ([feature](/features/mcp#when-a-server-asks-you-something)):
`GET /api/elicitations` lists the questions MCP servers wait on, in every
conversation (`topic_id` / `chat_id`, `mode` `form` \| `url`, `kind` `request`
\| `required`, the form's `fields`, `url_host`, `expires_at`); kept in memory
only. `POST /api/elicitations/{id}` answers one with `{action: accept|decline|cancel,
content?}` (`content` only to accept a form): `404` once it ended, `409` when
already answered, `422` when the content doesn't fit the fields.

**Approvals** ([feature](/features/approvals)): `/api/{topics|chats}/{id}/approvals`
(`GET` open rows, `POST /{approval_id}` to answer, `POST /resume` to stream the
rest of a parked turn; `409` while another turn holds the conversation) and `/api/approval-rules` (standing `allow` / `ask`).
Conversations carry `approval_policy` (`manual` \| `balanced` \| `plan` \|
`autonomous` \| `null` = inherit) and `pending_approvals`. Chats also return
`inherited_approval_policy` / `inherited_approval_plan_id` for model-delegated
plan discussions. Rule order: discussion → source conversation → global.

**Artifacts** ([workspace links](/features/workspaces#discussing-a-workspace)):
`GET /api/{topics|chats}/{id}/artifacts` (`workspace_slug`, `workspace_name`,
`path`, `source`: `assistant` \| `manual` \| `opened`, `exists`), `POST`
`{workspace_id, path, source?}` (idempotent), `DELETE …/artifacts/{artifact_id}`.
A successful workspace write tool call links its file automatically.

**Conversation model** (`llm_selection`, nullable, on chat/topic create, read
and `PATCH`):

```json
{
  "llm_selection": {
    "provider": "azure_foundry",
    "model": "my-gpt-4o",
    "category": null,
    "reasoning_effort": "",
    "context_tokens": 128000
  }
}
```

Exactly one of `model` or `category` (`efficiency` \| `balanced` \|
`intelligence`, with presets in that provider's scope). Unknown provider, bad
effort, extra fields or a budget outside 1,000–5,000,000 → `422`. `null` clears
it; omitting it leaves it. Side chats copy it; promotion keeps it. An
unconfigured explicit provider fails before streaming (`422` on
`GET /api/llm/models`, never a Mock catalogue; upstream failure `502`).

### Chats

- `POST /api/chats`: `autoname: true` lets the server replace the placeholder
  title; optional `role`.
- `POST /api/chats/start` `{prompt}`: a new chat whose first turn runs in the
  background, as the quick prompt bar sends it; answers like `POST /api/sessions`
  (`conversation_id`, `url`, `title`...). Unlike that one it is open to a paired
  device, and so to a [satellite's](/features/gateway) local UI.
- `POST /{id}/promote?collection_id=&parent_id=`: becomes a topic. A side chat
  becomes a child of its parent topic. The quoted reply is kept as
  `seed_content`.
- Side-chat fields on reads: `parent_topic_id`, `parent_topic_title`,
  `parent_message_id`, `seed_content` (all `null` otherwise).
- `POST /{id}/discard`: deletes an untouched side chat (`204`), else `409`.
- `POST /{id}/topic-note/draft` `{instructions?}` → `{text, topic_id, topic_title}`
  (nothing saved); `POST /{id}/topic-note` `{text}` files it into the topic
  (`201`). `409` without a linked topic.
- `POST /{id}/messages/suggest-name`; `GET /by-public-id/{uuid}` (archived
  included).

### Topic summary

Reads include an opaque `revision`: send it in `PUT`, as
`DELETE ?revision=`, and in `/resolve` (required). Stale → `409`.
`POST /resolve` `{revision, accepted: [i], reviewed?: [i]}`: without
`reviewed` it decides the whole proposal; with it, only those hunks
(`reviewed: [i], accepted: [i]` accepts one, `accepted: []` rejects it). Hunks
carry `base_start` / `base_end` offsets into the current content and are
renumbered after each decision. `POST /items` appends a `todo` or `important`
line. Changes emit `topic-summary.changed`. Not to be confused with
`POST /api/topics/{id}/summary` (the linked GitHub issue).

## Step plans

`/api/step-plans`: `GET` (`?topic_id=` / `?chat_id=`), `GET /archived`,
`POST` (`topic_id` or `chat_id`, `message_id` or `source_text`, `propose`; a
failed proposal → `502` but the plan is kept), `GET`/`PATCH`/`DELETE /{id}`.
Actions: `/amend`, `/propose`, `/suggest-missing`, `/start`, `/launch`,
`/steps`, `/review`, `/auto/start`, `/auto/pause`, `/assess`,
`/consolidation/chat`, `/consolidate/generate`, `/final/from-message`,
`PUT /final`, `GET /final/versions`, `POST /final/revert`, `/complete`,
`/send-to-source` (alias `/send-to-topic`), `/archive`, `/unarchive`.

Steps, under `/api/steps/{id}`: `PATCH`/`DELETE`, `/move`, `/accept`,
`/status`, `PUT /artifact`, `/versions`, `/artifact/revert`,
`/artifact/generate`, `/artifact/from-message`, `/assess`, `/suggest-substeps`,
`/chat`. Generation returns `{step, outcome}` with `outcome` = `published` \|
`discussion` \| `awaiting_approval`.

| Behaviour | Detail |
| --- | --- |
| Errors | rule violations `409`; garbled model reply `502` |
| Assess | one tool-capable model review, then deterministic checks; a failed or oversized review → `502`, draft kept. Reads include `gaps` and non-blocking `observations`. |
| Auto pause | recorded immediately; in-flight work may finish; nothing later starts; filed output isn't retracted |
| Amend | `{request, steps: [{title, instruction}], expected_state_token, topic_id \| chat_id, output_instructions?}`; atomic; stale token, wrong source or live run → `409`. Marks the final stale, keeps earlier final versions. `/launch` starts a user-approved plan. |
| Final | saving or restoring a **different** final moves a completed plan back to `consolidating` (`active` if cleared) |
| Archive | refused for a live run; every write on an archived plan → `409`; archive/unarchive invalidate `state_token`s |
| Step chats | excluded from `/api/chats` |

Creating a plan with a source records a `system` message with
`kind: "step_plan"` whose `content` is a `StepPlanTraceData` JSON string,
committed with the plan and never updated:

```json
{
  "kind": "step_plan_trace",
  "version": 1,
  "plan_id": 42,
  "title": "Count from 1 to 3",
  "prompt": "Count from 1 to 3, with one number per step.",
  "source": "submitted"
}
```

`source` is `submitted` (explicit `source_text`) or `topic_message` /
`chat_message`. The MCP `get_step_plan` result includes
`final_output.filed_in_current_source`.

## Agents

An agent's URL-safe identity is its **`public_id`** (`/agents/{uuid}`,
`/agent <uuid>`, [transfer](/features/transfer)), independent of Copilot SDK
session handles, which belong to a
[run](/features/agents-mode/orchestration#an-agent-is-a-definition-each-start-is-a-run).
`AgentSessionRead` embeds a nullable `current_run`.

| Route | Behaviour |
| --- | --- |
| `GET /metrics`, `GET /inbox` | fleet rollup; everything waiting on you |
| `blueprints` | CRUD + `/instantiate` |
| `/{id}/start` | launch a parked agent |
| `/{id}/runs`, `/runs/{runId}` | execution history: trigger, status, capability snapshot, tokens |
| `/{id}/events` | transcript page: `events`, `cursor`, `epoch`, volatile `pending` approvals and `thinking` (`{text, active}`), `reset`, `rewindable_run_ids`. Send `?after=<cursor>&epoch=` for deltas; `reset` means replace. `?agentRunId=` narrows to one run. Every event carries `agentRunId`; archived ones a stable `link_id`. Streaming frames are never archived. |
| `GET /{id}/rewind/preview?event_id=` | dry run of a rewind: file tracking, files that would change |
| `POST /{id}/rewind` | `{event_id, mode?}`, `mode` = `conversation` (default) \| `conversation-and-files` ([restores files](/features/rewind#restoring-files)). Irreversible. `409` mid-turn, for a workflow-driven run or untracked files; `400` outside the current session; `502` if the SDK cut fails (conversation unchanged). |
| `/{id}/artifacts` | list (`?runId=`), create, `GET /{aid}`, `GET /{aid}/raw` (a `link` redirects) |
| `/{id}/state` | [scratchpad](/features/agents-mode/artifacts-state#durable-state-the-private-scratchpad): `GET`, `PUT` by key, `DELETE /state/{key}`, `DELETE /state` |
| `/{id}/triggers`, `POST /hooks/{token}` | triggers and the public webhook |
| `GET /runtime`, `POST /runtime/cli`, `POST /runtime/start`, `POST /runtime/restart` | reachable with Agents mode **off**: capability probe (with the last start error), Copilot CLI download (poll `/runtime`), in-process start retry, supervisor restart (`409` if unsupervised) |

## Sub-sessions

`/api/sessions`: what the built-in MCP server's
[`sessions` tools](/features/mcp#sub-sessions) call, since turns and agent runs
live in the app process. Conversations are named by their public id
(`conversation_id`), whatever their kind (`topic`, `chat`, `agent`). A status
carries `conversation_id`, `kind`, `title`, `url`, `status` (`queued`,
`running`, `needs_approval`, `blocked`, `failed`, `cancelled`, `idle`),
`outcome`, `last_message_id`, `depth`, `parent`, `children` (a count) and
`tree_turns_left`: the turns its tree (or the tree it is the root of) may still
start under `sub_sessions_max_tree_turns`, `null` outside a tree.

| Route | Behaviour |
| --- | --- |
| `POST /api/sessions` | `{kind, prompt, title?, parent_conversation_id?, model?, role?, notify_parent?}` creates the conversation, links it to its parent and starts (or queues) its first turn. `201` with the status and `cursor`. Local only |
| `GET /{id}` | the status |
| `POST /{id}/send` | `{content, notify?}` starts a turn; returns the status and the `cursor` to read the answer from. Local only |
| `POST /{id}/notify` | hand the current run's outcome back to the parent after all (a `wait` timed out). Local only |
| `POST /{id}/cancel?cascade=true` | stops its turn or run and, with `cascade`, its descendants; returns `{cancelled}` (public ids). Local only |
| `GET /{id}/messages?since=&limit=` | user and assistant messages after `since` (`limit` 1–100, default 20), and `next_cursor`. Local only |
| `GET /{id}/children` | the statuses of its sub-sessions; feeds the strip above the composer |

`404` for an unknown conversation; `409` for a refusal, worded for the model:
`busy`, or a [limit](/features/mcp#sub-sessions) reached, naming its setting.
Local-only routes answer `404` through the [remote access](#remote-access)
tunnel; the status and children reads stay open for the UI.

## Workspaces

`/api/workspaces`: clones, sandboxed file tree, reads/writes,
`GET /{id}/discussions?path=` (chats/topics linking its files, `has_file`
first), `DELETE /{id}/folder?path=` (`400` root/outside, `409` for the
definitions folder). The workspace holding definition files is listed first
(`hosts_definitions: true`) and can't be deleted while it holds any.
`POST /attach` `{path, name?}` (local callers only) makes an existing folder
a workspace in place. Inside a git repository, the workspace's `path` is the
repository root and `subdir` the folder within it; otherwise `path` is the
folder. `DELETE /{id}` then leaves the folder on disk (`400` for a missing,
relative, already attached folder or one overlapping the data directory).
`POST /{id}/relocate` `{path}` (local callers only) points an attached
workspace at its folder's new place, keeping its id and slug, with the same
checks (`400` also for a workspace Precursor created). The list sets
`folder_missing` on an attached workspace whose folder isn't a directory here.

Moving files ([move to workspace](/features/workspaces#moving-a-file-to-another-workspace)):
`POST /{id}/move` `{path, target_workspace_id, target_path}` moves a file or
folder to another workspace and returns `{node, workspace_id, slug, moved}`
(`moved` counts files, a canvas's saved state included). `409` for a name clash,
definition files, unresolved conflicts in a git target or a reply being written
in a conversation using the file; `400` for an unsafe path, the Canvas
workspace as target or more than 500 files; `404` for a missing source.
`ConversationArtifact` rows follow the file; everything else that names its old
place resolves through a redirect. `GET /resolve?slug=&path=` says where a path
is now: `{status: "here" | "moved" | "missing", workspace_id, slug, path}` (for
`missing`, the last known place). `POST /{id}/rename` records the same redirect.
`GET /raw/{slug}/{path}` answers a moved file with a `307` to its new place.

Git, under `/{id}/git/`:

| Route | Behaviour |
| --- | --- |
| `GET status` | `branch`, `head`, `detached`, `upstream`, `ahead`/`behind`, `merging`, files with `code`, `orig_path`, `conflicted`, `browse_path` |
| `POST fetch` / `pull` / `push` / `commit` / `commit-push` | fetch updates counts only; pull fast-forwards; `commit` `{message, paths?}`; push publishes a new branch. `409` on a detached HEAD. |
| `POST discard?path=` | restore a file from HEAD |
| `GET diff?path=`, `GET file-versions?path=&original_path=&base=&head=` | diff editor sides `{original, modified, binary, too_large}` (over 2 MB: flag only). Revisions are commit ids or `HEAD` only. |
| `GET branches`, `POST switch` `{name}`, `POST branches` `{name}` (`201`) | `409` when work could be lost (named files), mid-merge, detached, or name taken; `404` unknown; `400` invalid name |
| `POST merge`, `GET conflict?path=`, `POST resolve` `{path, side?}`, `POST merge/complete`, `POST merge/abort` | merge the remote branch; `ok: false` + `status.merging` on conflicts; `resolve` keeps the saved file (`409` with markers) or `ours`/`theirs` |
| `GET log?limit=&skip=&path=`, `GET commits/{sha}` | paged history (`limit` 1–100, default 50), follows renames with `path`; commit detail with `body`, `parent`, `files` |

Paths are repo-relative; leaving the repo or touching `.git` → `400`. Names
with surrounding whitespace, control characters or ref-like prefixes
(`refs/…`, `heads/…`, `origin/…`, `HEAD`) are refused.

### Canvases

`/api/canvas` ([canvases](/features/canvas)): `GET workspace` (the built-in
Canvas workspace, created on first call), `GET /{conversation_id}` (a
conversation's canvases, newest first), `GET`/`PUT /{conversation_id}/{name}/state`
(`{state}`, the JSON a canvas page saves; `404` for an unknown canvas; a canvas
moved to another workspace is followed), `GET`/`PUT /state?slug=&path=` (the
same, by where the canvas is, in any workspace; `400` for a path that isn't a
canvas),
`PUT /folders/{folder}/name` (`{name}`: the name the Files tree shows for a
canvas folder; `null` or blank goes back to its conversation's title; returns
the folder's file node). An invalid conversation id → `400`. In the Canvas
workspace, `GET /api/workspaces/{id}/files` gives each conversation folder a
`display_name`, `custom_name` and `conversation` (`{kind, id, title}`). Canvas files themselves are served at
`/raw/canvas/<conversation_id>/<file>` and written with the workspace file
routes. `GET /api/skills` items carry `builtin` (built-in skills refuse edits
and deletion with `400`).

## Live sessions

`/api/live`: [live sessions](/features/live-sessions), segments, insights,
notes, summary, attendees.

- `POST /{id}/summary` `{template?, language?}`: unknown template `400`,
  unsupported language `422`; both remembered.
- `GET /summary-templates`: templates (`source: builtin | file`), `problems`,
  `languages`, last choices, definitions `folder`/`workspace`.
  `PUT /summary-templates/selection` (`204`); `POST /summary-templates/files`
  `{template, duplicate?}` returns the file to edit.
- `POST /{id}/segments/discard` `{ids}` deletes those transcript phrases and
  returns `{deleted}`; ids from another session are ignored.
- `POST /{id}/speakers/me` `{label, me?}` marks a speaker as you.
- `POST /{id}/suggest` `{question, speaker_label?}` streams a
  [suggested answer](/features/live-sessions#suggested-answers) (`token`, then
  `done` / `none` / `error`); needs the `answers` feature (`409`).
- `GET /{id}/transcripts`, `POST /{id}/summary/from-transcript`
  `{transcript_ids?, template?, language?}` for the linked Teams meeting.

## Precursor IQ

All but `status` answer `404` when `PRECURSOR_IQ_ENABLED=false`.

| Route | Returns |
| --- | --- |
| `GET /api/iq/retrieve?q=&limit=&sections=` | ranked `hits` (citation `id`, `section`, `field`, `source_kind`, `ref`, `url`, `snippet`, `score`, …; a canvas hit has `field` `canvas`, the canvas's title and a `url` that opens it), a grounding `markdown` block, `lexical_backend` (`fts5` \| `tsvector` \| `like`), `semantic`, `pending`. Unknown section → `422`. |
| `POST /api/iq/ask` `{question, sections?}` | cited `answer`, `model`, `citations`, `sources`; no model call when nothing matches; `502` on provider failure |
| `GET /api/iq/status` | index counts, embedding state |
| `POST /api/iq/embeddings/test` `{provider?, model?}` | `ok`, `dimensions`, `latency_ms` or `detail` |
| `POST /api/iq/reindex` | requeue everything, rebuild in background |

## Definitions

**Work in progress** ([feature](/features/definitions)).

| Route | Behaviour |
| --- | --- |
| `GET /check` | per-file and cross-file errors, warnings (unknown roles/MCP servers), `linked` rows |
| `POST /export` | write files for agents/workflows that have none (`?overwrite=true`; not in files mode); needs Agents mode |
| `GET /file-issues?workspace_id=&path=` | findings placed in the text (1-based, end-exclusive, UTF-16 columns) |
| `GET /schema/{kind}` | JSON Schema for `agent` \| `workflow` \| `summary` (from `docs/schemas/`) |
| `POST /accept` `{kind, id, content_hash}` | accept permission changes listed in `definition.review` |
| `GET /status`, `GET /migration`, `POST /migrate` `{acknowledge}`, `POST /revert`, `GET /migration/items/{kind}/{id}`, `POST /finalize` `{confirm: true}` | the [migration](/features/definitions#getting-there-from-today-s-data); `migrate` returns `ok: false` + `mismatches` without switching on failure; `finalize` is irreversible |

In files mode (`PRECURSOR_DEFINITIONS_SOURCE=files`), agent and workflow
payloads carry `definition: {state: file | invalid | none, path, message}`, and
runs carry `definition_path` / `definition_hash`.

## Plugins

| Route | Behaviour |
| --- | --- |
| `GET /api/plugins` | frontend extension descriptors |
| `GET /installed`, `PUT /installed/{id}` | installed plugins with `source`; enable/disable |
| `GET`/`PUT /installed/{id}/settings` | the plugin's opaque settings document |
| `GET /catalog` | the bundled [catalogue](/plugins), annotated with what's installed; ungated |
| `GET /versions?package=`, `GET /updates` | releases of a name or GitHub repo; newest per installed plugin (cached, `?refresh=true`) |
| `POST /install` `{package, version?}` | name, GitHub repo link or any requirement; latest = a floor at the newest release |
| `POST /installed/{id}/upgrade` `{version?}`, `DELETE /installed/{id}` | moves or removes only that plugin |
| `POST /restart` | `202` |

Install, upgrade, uninstall and restart are behind
[three gates](/reference/plugins#why-installing-is-opt-in). Install, upgrade and
uninstall answer with `restart_required` and `host_upgrade` (the nightly
Precursor moved to when its own build is no longer published, else `null`).

## Remote access

[Remote access](/reference/architecture#security-deployment-model) through a
tunnel (ADR-0002). A request with forwarding headers is *remote*; once remote
access is on it needs the session cookie from pairing.

| Route | Behaviour |
| --- | --- |
| `GET`/`PUT /api/remote/access` `{enabled}` | the switch, the paired devices, and when a pairing code is pending. A device's `last_used_at` is its last request: exact while the process runs, else to within an hour. Local only |
| `POST /api/remote/pairing` | mints a one-time code (30 min): its `path`, and with the tunnel up its full `url` and `qr_svg`. `409` while remote access is off. Local only |
| `DELETE /api/remote/sessions/{id}`, `DELETE /api/remote/sessions` | revokes one or every paired device. Local only |
| `PATCH /api/remote/sessions/{id}` `{label}` | renames a paired device (1 to 120 characters, trimmed, non-printable characters dropped) and returns it (`id`, `label`, `created_at`, `last_used_at`). `404` for an unknown device. Local only |
| `GET /api/remote/link` | the tunnel's bare address `url` and its `qr_svg`, for a paired device that lost it (no pairing code: the device is still paired). `409` while the tunnel is down. Local only |
| `GET /api/remote/pair?code=` | opened by the phone through the tunnel: sets the session cookie and redirects to `/` |
| `GET /api/remote/context` | `{remote}`: whether this request came through a tunnel or proxy |
| `GET`/`PUT /api/remote/tunnel` `{running, revoke_sessions?}` | the dev tunnel: `state` (`missing_cli`, `signed_out`, `stopped`, `starting`, `active`, `error`), `url`, `error`, and `replaced_at` (when a deleted tunnel was replaced by a new one, with a new address). Starting it turns remote access on. Local only |
| `GET /api/remote/health` | `{ok}`, what the tunnel's watchdog probes through the public address |
| `POST /api/remote/satellites/pairing` `{name}` | a one-time pairing link for a [satellite](/features/gateway) named `name` (also its MCP server name): `link` (tunnel address, code, tunnel connect token), the `commands` to run on its machine, `expires_at` (30 min). `409` while remote access is off, the tunnel is down, or the name is another MCP server's. Local only |
| `POST /api/remote/satellites/pair` `{code, name}` | the satellite's exchange: its session `token` (shown once). Pairing a name again replaces its session. Open through the tunnel, like `/pair` |
| `GET /api/satellite-files` | the paired satellites whose tools are on, for [Files](/features/workspaces#a-satellite-s-folders) and the agents' **Run on**: `name`, `online`, `agents` (online, with a Copilot CLI for this gateway's agents, as its `hello` says). Also for paired devices |
| `GET /api/satellite-files/{name}/roots` \| `/list?path=` \| `/read?path=` | a satellite's shared folders, read on demand: its roots (`path`, `write`, `commands`, `agents`); one folder (`entries` of `name`, `type`, `size`, `truncated` past 500); a text file (`content`, `size`, `truncated`). `403` with the satellite's refusal, `404` unknown or switched off, `503` offline, `502`/`504` no usable answer. Read only |
| `GET /api/satellite-files/{name}/raw?path=[&download=true]` | a file's bytes up to the satellite's read limit (`X-Satellite-Truncated`); images and PDFs inline, HTML, SVG and text inline under `Content-Security-Policy: sandbox`, anything else (or `download`) as an attachment, always `nosniff` |
| `GET /api/remote/satellites/{name}/shares` | what a paired satellite shares, as it says itself: `online`, `roots` (`path`, `write`, `commands`, `agents`), `error`. Read only: a satellite's policy is changed on the satellite (ADR-0003 §16). `404` for an unknown satellite. Local only |
| `WS /api/remote/satellites/connect` | the satellite's connection, with its session cookie: JSON frames `hello`, `token`, `open`, `close`, `mcp` (ADR-0003), and for [agents that run on it](/features/gateway#an-agent-that-runs-on-the-laptop) `call` / `reply` and the byte streams `stream_open` (`cli`, `pipe`) / `stream_data` / `stream_close`. Closed with `4401` for no satellite session or once signed out (local or remote alike) |
| `PUT /api/agents/{id}/host` `{satellite, folder}` | where an agent runs: `satellite` null for this gateway, else a paired satellite and an absolute folder there (the satellite checks it lets agents run). Drops its live session. `409` while it runs, `422` for an unknown satellite or a relative folder. The agent's `satellite` and `satellite_folder` are in its read model; `POST /api/agents` takes them too, and a workflow step's `satellite` / `satellite_folder` (in `steps` of a workflow's create or update) run that step's agent there, with the same `422` |
| `/api/remote/satellites/{name}/mcp` (MCP over streamable HTTP) | satellite `name`'s tools for this gateway's [agents](/features/gateway#satellites-for-agents-and-workflow-steps): its live catalogue (or the last one while offline), a call never run twice (after a short drop, asked again by its id and answered from the satellite's journal). Needs the `X-Precursor-Relay` token the app hands its own agents (one per satellite, new at every start), a loopback `Host`, and the satellite paired with its tools on; `403` or `404` otherwise. Local only |

Local-only routes answer `404` to remote requests, paired or not. A device in
`/api/remote/access` has a `kind` (`device` or `satellite`, whose `label` is its
name and can't be renamed) and, for a satellite, `online`.

## Model settings

`GET`/`PUT /api/settings`:

- `model_fallbacks` (default `{"categories": []}`): ordered
  `{id, label, presets}` categories; each preset has `provider` (or `agents`),
  `model`, `reasoning_effort`, `context_tokens`, `context_tier`, with
  [defaults](/reference/configuration#llm-provider). Replaced as a whole;
  omit to keep. Invalid scope, id, effort/tier, duplicate preset, blank/`auto`
  model or out-of-range budget → `422`.
- `llm_model_category` / `agents_model_category` (`null` \| `efficiency` \|
  `balanced` \| `intelligence`): selecting one keeps the manual defaults;
  setting `llm_model` / `agents_default_model` clears it unless the category is
  sent too. Unknown or empty category → `422`. `llm_category_preset` is a
  read-only preview of the first candidate.
- Fallbacks never rewrite settings, agent definitions or workflow pins. The
  model actually used is reported in `done.model`, on the message and in usage;
  SDK sessions archive `model_selected` and `model_fallback` timeline events.

## Streamed turn events

Each `…/messages/stream` response is its own SSE stream:

| Event | Payload |
| --- | --- |
| `turn` | first event: `{turn_id}`, the id `…/steer` addresses |
| `user_message` | the persisted prompt, with `public_id`; also a message sent with `…/steer`, saved once the model takes it, with its `steer_id` |
| `reasoning` | `{content}`, a chunk of the model's [thinking](/features/topics#watching-the-model-think), ahead of that round's deltas |
| `delta` | answer text |
| `tool_calls` | the round's calls; `assistant_id` and `public_id` of the assistant row |
| `tool_result` | call id, name, arguments, result, error flag, and `link` `{slug, path}` when it touched a workspace file (stored on the tool message too) |
| `usage` | per metered round: `message_id`, prompt/completion/total and cache tokens |
| `mcp_auth_required` | a tool call needs an interactive sign-in (`server`, `message`, `tool`) |
| `system` | a notice, e.g. an MCP server was unavailable |
| `approval_required` | ends a turn that needs [approval](/features/approvals), instead of `done` |
| `done` | final message, `public_id`, `model` actually used; a turn that takes a steered message after answering sends a second `done` |
| `suggestions` | follow-up suggestions for the answer (`message_id`, `items`) |
| `error` | the turn failed; an `Error: …` system message is also persisted |

Reasoning is stored per round on the assistant message (`reasoning`, `null`
when none) and never replayed to the model.

## Real-time events

`GET /api/events` is the SSE stream for cross-window sync. Requests send
`X-Client-Id`; a client's own events are filtered out.

| Event | Fires when |
| --- | --- |
| `topic.changed` | topic metadata or state changed |
| `chat.changed` | chat metadata changed (e.g. [auto-naming](/features/chats#chats-name-themselves); then sent to every client, including the originator) |
| `message.changed` | a message was added or edited |
| `stream.started` / `stream.ended` | a turn began / completed |
| `read.changed` | a conversation was marked read |
| `reminder.changed` | a [reminder](/features/scheduler) was created, fired or cleared |
| `wakeup.changed` | a conversation was [paused](/features/scheduler#self-wakeups), woken up or its wakeup cancelled |
| `agent.changed` | an [agent](/features/agents-mode)'s state or events moved |
| `meeting.changed` | a [live session](/features/live-sessions) was created, renamed, ended or deleted |
| `workflow.changed` | a [workflow](/features/workflows) step or status changed, or its definition was edited; carries run status and workflow name, and `message` when a scheduled run didn't start (why; sent once per new reason) |
| `step-plan.changed` | a [step plan](/features/step-by-step) or step changed; carries `step_plan_id` |
| `sub-session.changed` | a [sub-session](/features/mcp#sub-sessions) was spawned, started, came to rest or was cancelled; carries the parent's public id as `parent_id`, and goes to every window |
| `topic-summary.changed` | a [status brief](/features/topic-summary) changed; carries `topic_id` |
| `approval.changed` / `approval.parked` | a tool approval was created, answered or parked |
| `elicitation.changed` | an MCP server's [question](/features/mcp#when-a-server-asks-you-something) opened, was answered or ended; carries `topic_id` or `chat_id` |
| `mcp.auth_required` / `mcp.auth_url` / `mcp.auth_resolved` | an [MCP server](/features/mcp) needs, opens or completed an interactive sign-in |
| `mcp.server_state` | a server finished [warming up](/features/mcp#startup-and-the-first-prompt); carries `state` and tool count |

`agent.changed` and `read.changed` carry `agent_run_id` beside
`agent_session_id`.

### Events raised in a subprocess

Stdio MCP servers (including `precursor`) share the database but not the
in-process bus. They publish through `POST /api/events/publish`, with the
per-run token the app put in their environment, in `X-Precursor-Event-Token`
(wrong or missing → `403`). Relayed events go to every window (empty
`client_id`). Only data-refresh types are accepted (`topic.changed`,
`message.changed`, `reminder.changed`, `wakeup.changed`, `read.changed`, `agent.changed`,
`meeting.changed`, `workflow.changed`); anything else, such as `mcp.auth_url`,
is a `400`.

# Architecture and reuse map

Where code goes in Precursor, and the building blocks to reuse before writing
new ones. Read this before adding a feature; update it when you add a building
block others should reuse.

The rule of thumb: **look for an existing helper first, extend it if it almost
fits, and only then write a new one, in the shared place listed here.** Copying
a block from a neighbouring file is the one option that is never right; the
quality ratchet (below) will flag it.

## Layout

```
precursor/backend/
  main.py            app factory + lifespan (starts/stops background components)
  clock.py           utcnow(): the one source of "now" (aware UTC)
  config.py          env settings (get_settings); per-user settings live in the DB
  db.py              engine, SessionLocal, get_session
  lookups.py         get_or_404
  models/            SQLAlchemy models (Alembic owns the schema)
  schemas/           Pydantic models: the single source of truth for API shapes
  routers/           thin FastAPI routers: validate, call a service, return a schema
  services/          the logic; one module per concern
    agents/          agents mode: AgentManager (manager.py) delegates each concern to a
                     collaborator (runs, session_pool, turns, event_handling, goal_loop,
                     watchdog, timeline, permissions, ...)
      workflow_engine/   the workflow coordinator, one module per concern; workflow.py re-exports it
    manager/         `precursor manager`: the Precursor Manager window (pywebview) and the
                     bridge its page calls (ManagerApi)
    quick/           `precursor quick`: the quick prompt bar (pywebview), its global shortcut
                     (registered by the tray) and its settings
    satellites/      the gateway side of satellites (ADR-0003): hub, link, entries, frames, the agents' relay
    satellite_node/  a satellite's own process: config, policy, tools, outbound link
    mcp/             MCP client (client.py) and built-in servers
      precursor_tools/   tools of the built-in "precursor" server, one module per group
frontend/src/
  App.tsx            AppShell around the workspaces (one today, on the browser history)
  lib/               API client, stores, hooks, pure helpers
    generated/       apiTypes.ts, generated from the backend (never edit)
  components/        React components; a feature with several files gets a folder
    tabs/            the window's tabs: TabHost (one TabWorkspace per mounted tab, hidden ones `hidden` + `inert`), TabBar,
                     TabSheet (phones), tab shortcuts
    sidebar/         the sidebar's parts: section rail and switcher, header, topic tree and rows
    shell/           AppShell (app-wide: settings and archive panels, command palette, global
                     shortcuts, read sync, desktop notifications, app-level window events) and TabWorkspace (one view:
                     section, selection, controllers, sidebar, main pane, document title)
    manager/         the Precursor Manager page (second Vite entry, manager.html): talks to
                     Python only through the pywebview bridge (bridge.ts)
  quick/             the quick prompt page (third Vite entry, quick.html), same bridge pattern
    settings/        the settings panel's tabs, their state hooks and cards
    agent/           the agent cockpit (AgentView): timeline, panes, insights rail, start form
tests/               pytest suite (backend); frontend unit tests sit next to the code (*.test.ts)
scripts/             CI and maintenance scripts (stdlib-only where they run in hooks)
  agent_*.py         deterministic steps of the agent workflows; agent_github.py holds gh calls,
                     and owned comments (ADR-0001)
  changelog_fragments.py  checks changelog.d/ fragments and folds them into CHANGELOG.md
```

## Backend building blocks

| Need | Reuse | Where |
| --- | --- | --- |
| The current time (timezone-aware UTC); ruff's `DTZ` rules reject naive datetimes | `utcnow()` | `clock.py` |
| Fetch a row by id or return 404 | `get_or_404(session, Model, id, "X not found")` | `lookups.py` |
| Same, as a route dependency | `get_topic_or_404`, `get_chat_or_404` | `routers/deps.py` |
| Keep a route off a paired phone (local-only), or tell a tunneled request from a local one | `Depends(require_local)`; `is_remote(scope)` | `routers/deps.py`, `services/remote_access/` |
| Named instances (registry, port per instance, the instance this process runs as); choose one before settings load | `instances.select` (from `main()`), `all_instances`, `find`, `port_of`; `get_settings().instance` | `instances.py`, `instance_cli.py` |
| Drive another instance's process (status, start, stop, its ports and login item) or every instance at once (`--all`, updates) | `supervisor.*(cfg=instance.settings())`, `supervisor_ports`, `autostart.app_unit(name)`; `supervisor_fleet` (`each`, `running`, `while_stopped`, `raise_failures`) | `supervisor.py`, `supervisor_ports.py`, `autostart.py`, `supervisor_fleet.py` |
| `Settings` as a process with another environment would read them (its variables and its `.env`'s `${VAR}` references), without touching `os.environ` | `scoped_settings.settings_in(environ, **kwargs)` | `scoped_settings.py` |
| A Windows Start menu shortcut to a `pythonw` command (no console window) | `start_menu.Entry` (an `autostart.Unit`), `start_menu.install` / `uninstall` | `start_menu.py` |
| Add, rename, recolour or remove a named instance; the next free port; whether `remove` would delete its data | `instances.add`, `rename`, `set_color`, `remove`, `suggest_port`, `owns_data` | `instances.py` |
| An instance's state (the tray's icon, Precursor Manager), and per-instance actions: open, data folder, log | `tray_instances.poll` / `row_of`, `open_in_browser`, `reveal_data_dir`, `open_log_file`, `log_file` | `tray_instances.py` |
| An action of the Precursor Manager window (a method the page calls through pywebview's `js_api`) | a method on `ManagerApi` returning a fresh `Snapshot`; a login item around a change: `manager.login_item` (`lifted`, `rename_with_login_item`, also used by `instance rename`); open the window from another process: `manager.launch.spawn` | `manager/api.py`, `manager/login_item.py`, `manager/launch.py` |
| Another pywebview window (its own process, spawned by the tray), or a system-wide shortcut | `manager.window` (`page(name)`, `gui_kwargs`), `manager.launch` (`command(*args)`, `error_log(name)`); `quick.hotkey.register(shortcut.parse(spec), callback)` | `manager/`, `quick/` |
| Where the built SPA or docs are (wheel or checkout) | `frontend_dist_dir`, `website_dist_dir` | `frontend_assets.py` |
| An inter-process lock on a file, or "is a live process using this data dir" (released by the OS when the process dies) | `file_lock.lock(handle, blocking=)` / `unlock`; `instances.claim_data_dir` / `data_dir_in_use` | `file_lock.py`, `instances.py` |
| Restore a folder backup (plan, refusals, merge, DB swap); hold the data dir while doing it | `restore.build_plan` / `describe` / `apply`; `instances.exclusive_data_dir`; the CLI is `restore_cli` | `services/restore.py`, `restore_cli.py`, `instances.py` |
| DB session in a route | `Depends(get_session)` | `db.py` |
| DB session outside a request (tasks, streams) | `async with SessionLocal() as session` | `db.py` |
| A per-user setting stored in the DB | a `resolve_*` function | `services/app_settings.py` |
| Write or delete one `AppSetting` row outside the settings router (state a service keeps) | `store_setting`, `delete_setting` | `services/setting_rows.py` |
| Anonymous, opt-in usage data (heartbeat, sanitised error reports) to Application Insights | `services/telemetry/` (`appinsights.envelope`/`post`, `prefs`, `TelemetryTicker`) | `services/telemetry/` |
| A background job that wakes every N seconds | subclass `BackgroundPoll`; expose `get_x = X.instance`; add it to the lifespan list in `main.py` | `services/background_poll.py` |
| An age-limited cleanup sweep | `cutoff`, `replace_column`, `delete_rows`, `rowcount`, `SessionFactory` | `services/retention_sweep.py` |
| Report what a sweep did | `SweepResult` | `services/sweep_result.py` |
| A working directory for a process Precursor starts (an agent's session, a stdio MCP server), never the data dir itself; the sweep that bounds it | `agent_work_dir`, `claim_agent_dir` (before a turn uses the folder), `stdio_cwd` (`mcp_work_dir`, `runs_in_app_dir`), `prune_work_dirs` | `services/work_dirs.py` |
| An `asyncio` lock kept in a module or a singleton (outlives one event loop: the tests run many) | `LoopLock()`, used like `asyncio.Lock` (`async with`) | `services/loop_lock.py` |
| Run a conversation turn in the background, stop it, or hand it a message sent while it runs | `lifecycle_stream`, `cancel_running_turns`; `turn_steering.enqueue` | `services/turn_lifecycle.py`, `services/turn_steering.py` |
| Start a chat or topic turn without racing another (one turn at a time): reserve before the first await, the turn you `track` takes it over | `turn_lifecycle.reserved` (`TurnBusy`), `is_busy`; in a route, `with turn_slot(kind, id):` around all it stores (409) | `services/turn_lifecycle.py`, `routers/deps.py` |
| Run a headless turn and wait for it, reserved and stoppable (`TurnBusy` if taken, `TurnStopped` on Stop); wait for a conversation to be free | `turn.run_topic_turn` / `run_chat_turn` (over `turn_lifecycle.run_tracked`); `conversation_idle.wait_until_free`; in a route, `with turn_refusals():` (409) | `services/turn.py`, `services/conversation_idle.py`, `routers/deps.py` |
| A headless turn that must survive a restart: store its user message and a pending row in the commit that consumes its trigger, run from the stored message, clear it when the turn ends; recover a leftover row by what followed its message | `durable_turns.stage` / `clear` / `find` / `outcome` (`PendingTurn`) | `services/durable_turns.py` |
| Pause a topic, chat or agent and send it a prompt later (self wakeup) | `wakeups.schedule` / `cancel`; `WakeupTicker` wakes it; turns get the tools from `wakeup_tools.loop_kwargs` | `services/wakeups.py`, `services/wakeup_ticker.py`, `services/wakeup_tools.py` |
| Prepare a conversation turn (topic or chat) | `conversation_turn.py`; persist the reply with `persist_final_turn` (`turn_engine.py`) | `services/` |
| A new AgentManager concern | a collaborator class in `services/agents/` holding a `manager` back-reference (only a `TYPE_CHECKING` import of the manager), with a same-named delegate on `AgentManager` | `services/agents/` (e.g. `turns.py`) |
| A tool on the built-in MCP server | `@mcp.tool()` in the matching `precursor_tools/<group>.py`, gated with `_section_enabled`; new groups are added to `precursor_tools/__init__.py` | `services/mcp/precursor_tools/` |
| What a headless turn (and its resume after an approval) keeps of the built-in `precursor` server: never all of it, since `post_message` would recurse | `HEADLESS_PRECURSOR_TOOLS` (the `WORKSPACE_*_TOOLS` and `CANVAS_*_TOOLS` sets); extra tools for one kind of turn (skills for a step draft, sessions for a sub-session) are added by `headless_tools.precursor_tools`; a headless resume keeps the parked turn's set with `resumed_precursor_tools` (its parked calls note `session_tools`) | `services/workspaces.py`, `services/headless_tools.py` |
| An Entra ID token from the Azure CLI sign-in (`az login`, optional tenant) | `AzureCliTokenProvider(tenant, resource)`; narrow its `error` to your own type | `services/azure_cli.py` |
| What went wrong in an MCP connect or call: the real cause inside an exception group, a plain description, a dead session vs. a wrong call | `_find_in_exception`, `_describe_exception`, `is_transport_failure`, `describe_transport_failure` | `services/mcp/failures.py` |
| Sign an MCP server's requests with an Azure CLI Entra token; read the tenant and resource it advertises | `build_auth`, `AzureCliBearerAuth`, `detect_server_auth` | `services/mcp/entra_auth.py` |
| Browser OAuth sign-in for an MCP server, built-in or user-added: its profile, a stored server's profile, the one lookup for any server, a sign-in the server itself didn't ask for, the client it presents (entered, or registered by the server), the sign-in user servers share | `OAuthProfile`; `user_oauth.profile_from_row` / `profile_of`; `oauth_registry.profile_for_server` / `credential_key`; `oauth_challenge.force_authorization`; `oauth_clients` (`static_client`, `load_registration` / `store_registration` / `drop_registration`); `oauth_groups` (`resolve`, `reconcile` / `install`, through `user_servers.sync_oauth` / `install_oauth`); in the SPA, `mcpSignIns` (`mcpAuthFamily`, `useOAuthServers`); the flow itself: `workiq_preview.build_oauth_provider`, `reauthenticate_workiq` | `services/mcp/oauth_profile.py`, `user_oauth.py`, `oauth_registry.py`, `oauth_challenge.py`, `oauth_clients.py`, `oauth_groups.py` |
| A conversation's canvases (built-in `canvas` workspace, one folder per conversation), their state and prompt block | `canvases.py` (`write_canvas`, `list_canvases`, `ensure_canvas_workspace`) | `services/canvases.py` |
| A canvas folder's display name in the Files tree (user override, else the conversation's title) | `canvas_folders.describe_folders`, `set_folder_name` | `services/canvas_folders.py` |
| An image as a model gets it (at most 2048 px and ~2.25 MB, cached beside its blob); a derived file stored beside a blob | `image_downscale.model_image` / `warm_model_image`; `blob_store.sidecar_path`, `write_sidecar` | `services/image_downscale.py`, `services/blob_store.py` |
| Zip a folder for the folder backup (size cap, `.gitignore`, `.git/` skipped, atomic write), prune old archives, describe skipped files | `archive_folder`, `prune_archives`, `describe` | `services/backup_archive.py` |
| A skill shipped with Precursor | a `SKILL.md` in `builtin_skills/<name>/`; `skills.builtin_instructions(name)` reads it | `builtin_skills/`, `services/skills.py` |
| Where a workspace's files are on disk (an attached folder, or `workspaces_dir/<slug>`), from any process including the stdio MCP servers | `workspace_root`, `browse_root` | `services/workspace_paths.py` |
| Attach an existing folder as a workspace, or point an attached one at its folder's new place (same checks, same id) | `attach_folder`, `relocate_folder`, `check_attachable` | `services/workspaces.py` |
| Move a file or folder to another workspace; where a moved path is now (one hop); keep artifacts and links following a move or an in-app rename | `workspace_move.move`; `workspace_redirects.resolve` / `apply_moves`; a moved canvas: `canvas_moves` (`locate`, `moved_canvases`, `state_of`) | `services/workspace_move.py`, `services/workspace_redirects.py`, `services/canvas_moves.py` |
| Links to topics, chats and messages | `app_base_url`, `topic_paths`, `message_path`, `message_url`; a workspace file beside its conversation: `workspace_file_url` | `services/links.py`, `services/message_links.py` |
| A canvas's readable text (HTML, SVG, draw.io labels, Mermaid) and title; where an assistant-written canvas is now and whose it is, from its artifact row | `canvas_text`; `canvas_links.artifact_canvases`, `fence_body` | `services/canvas_text.py`, `services/canvas_links.py` |
| References a plugin can follow (links, ids, live slugs, canvas fences), canvases it can list, search and embed, a live session's digest | `plugin_references` (`find_reference`, `conversation_canvases`, `find_canvases`, `embed_canvas`, `read_live_session`), exported by `plugin_api` | `services/plugin_references.py` |
| Let an MCP server ask the user during a tool call (elicitation): a call the question can reach, the session's callbacks, the turn it goes to (attended or not), the pending questions | `elicitation.call` (the tool loop's calls), `elicitation.session_kwargs` (every session), `elicitations.bind_owner` (`turn_lifecycle` binds it per turn), `elicitations.ask` / `answer` / `pending`; the form: `elicitation_form.parse_form` / `check_content`; a question that ends the call (stateless revision): `input_required.call_tool` (the worker's calls) | `services/mcp/elicitation.py`, `services/elicitations.py`, `services/mcp/elicitation_form.py`, `services/mcp/input_required.py` |
| Start an MCP session in the revision its server is best served by: the `initialize` handshake, or MCP's stateless revision (2026-07-28) for an HTTP server that keeps no session; what a server turned out to speak | `session_open.started_session`, or `negotiation.connect(session, entry)` instead of `session.initialize()`; `negotiation.learned`; whether an HTTP session's server kept a session: `keeps_session` on `transport.streamable_http_session`'s session | `services/mcp/negotiation.py`, `services/mcp/transport.py` |
| Open an MCP client session for an entry, whatever its transport (HTTP, stdio, satellite) | `session_open.started_session` (started: handshake or stateless revision, what the client manager uses), `transport_session` (not started yet); the transport types `ExternalTransport`, `MCPTransport` | `services/mcp/session_open.py` |
| A satellite of this gateway (ADR-0003): who is online, an MCP session over its link, a call that never runs twice, its MCP entry and enable switch | `satellites.hub` (`get_hub`, `satellite_session`, `SatelliteOffline`, `SatelliteCallLost`, its next connection `next_link`), `calls.call_satellite` (after a drop, asked again by its id from the satellite's `satellite_node.journal`), `entries.sync_entries` / `enable` / `mark_online`; frames and MCP sessions over one socket: `frames`, `mux.McpMux` (both sides); a satellite as an HTTP MCP server for this gateway's agents (loopback, a token each): `relay.relay_url` / `relay_token`, `relay.call`; a read-only call for the gateway's own pages (never a model's): `reading.read` (`ReadRefused`, `ReadFailed`); its folders in Files: `files.list_dir` / `read_text` / `read_bytes`; what a satellite coming back sets off (waiting wakeups and workflow steps): `online.on_back`, `workflow_engine.satellite_wait`; an agent run on it: `remote_agents.runtime_of(name).client()` (the satellite's Copilot CLI over `cli` streams, MCP servers run here through `pipe` streams), `streams.CallMux` / `StreamMux`, and `agents.hosts.AgentHosts` (its HTTP MCP servers through `http_bridge`); where an agent or a step runs, checked: `agents.host_check` (`HostError` is a 422) | `services/satellites/` |
| The satellite's own process: its pairing, its policy (shared roots, writing, commands), its tools, its outbound link, the gateway's UI on its port and its lifecycle | `satellite_node.config`, `policy.locate` / `load`, `tools.build_server`, `link.SatelliteLink`, `proxy.SatelliteProxy`, `runtime.serve` / `run`, `runtime_state.read_link_state`, `service.run_if_satellite`; its settings (read and narrow at once, widen only by a proposal its own page approves): `settings_service.SatelliteSettings`, `widening.classify`, `settings_api.handle`, its own area on the other loopback socket `area.SatelliteArea` and the UI-origin API `local_api.SatelliteLocalApi`, `policy.save` / `read_for_edit`, the page `frontend/src/satellite/` and the shared editor `components/satellite/SatelliteEditor` (`lib/useSatelliteSettings`), the gateway's read-only view `satellites.shares.read_shares`, the Manager window `manager.sharing`; the gateway's agents that run on it: `agents_host.AgentsHost` (its Copilot CLI), what reaches that CLI `cli_guard.CliGuard`, `pipe`; the CLI is `satellite_cli` | `services/satellite_node/`, `satellite_cli.py` |
| Spawn, drive or read a conversation programmatically (sub-sessions): limits, queue, hand-back to the parent | `sub_sessions.spawn.spawn` / `send` / `cancel`, `status.describe`, `handback` | `services/sub_sessions/` |
| Call the app's REST API from a stdio MCP tool (work that lives in the app's event loop); the route's handler in-process when the tool runs in the app, else the route over loopback | `app_call`, `app_post`; `route_call(method, path, local, payload)` | `services/mcp/precursor_tools/_app.py` |
| Give a plugin conversations, tools and chats of its own (owned chats, a headless assistant turn in any topic or chat heard as it streams, on a model for that turn only, the tool servers' list, a direct read-only tool call) | `plugin_api`: `create_chat` / `owned_chats`, `ask_assistant` (`on_text`, `servers`, `model`), `tool_servers`, `call_tool`; a headless turn's extras: `turn.TurnOptions` (`selection`, `attended`); a model for one turn: `resolve_turn_settings(selection=)` | `services/plugin_chats.py`, `services/plugin_conversations.py`, `services/plugin_tools.py`, `services/turn.py` |
| Resolve what a plugin names a conversation by (a `ConversationRef`, or a chat id); its lines under a kind in any topic or chat; the conversations it took part in | `plugin_targets` (`target_of`, `load_target`, `turn_model`); `plugin_lines` (`append_message`, `recent_messages`, `check_message_kind`); `plugin_activity.plugin_conversations` | `services/plugin_targets.py`, `services/plugin_lines.py`, `services/plugin_activity.py` |
| Let a plugin answer the approvals a turn parked on in a topic or chat and resume it headless (what waits, the decision, the rest of the turn) | `plugin_api`: `pending_approvals`, `decide_approval`, `resume_assistant` | `services/plugin_approvals.py` |
| Create a topic / an agent outside its router | `topic_create.create_topic`, `agents.spawn.spawn_agent` (`require_runtime` checks Agents mode) | `services/topic_create.py`, `services/agents/spawn.py` |
| Delete a chat for good outside its router (step-plan links, canvases and their moves go with it) | `chat_delete.delete_chat(session, chat)` | `services/chat_delete.py` |

Conventions that keep this reusable:

- Routers stay thin. Anything a second router, a ticker or an MCP tool could
  need goes in `services/`.
- Every JSON response declares a Pydantic `response_model`. A `dict[str, Any]`
  response gives the frontend no type (it is counted by the ratchet).
- Use `Literal` for fields with a fixed set of values, so the generated
  frontend type is exact.

## Frontend building blocks

| Need | Reuse | Where |
| --- | --- | --- |
| Call the API | `api.*`; new endpoints go through `call("METHOD /path", { path, query, body })`, typed from the backend's schema | `lib/api.ts`, `lib/apiClient.ts` |
| Read or change the route (path, query, hash) of the view you are in | `useRouteSource()` (`location()`, `navigate(url, { replace })`, `subscribe`, `onPop`) in handlers and effects, `useRoute()` to re-render on change; parsers (`parseAppRoute`, `parseWsRoute`...) take its `Loc`. Never read `window.location` or write `history` for app routing. The default source is the browser history; `createMemoryRouteSource` backs a view that isn't on screen | `lib/useRoute.tsx`, `lib/routeSource.ts`, `lib/routes.ts` |
| Stream a chat reply | `streamChat` and friends (POST + SSE) | `lib/sse.ts` |
| Types of what the API sends and accepts | aliases of the generated types (`export type X = Api.X`) | `lib/types.ts`, `lib/generated/apiTypes.ts` |
| A store shared across components | extend `VersionedStore` (class) or use `Emitter` (module functions); read it with `useStoreVersion` | `lib/externalStore.ts` |
| A list loaded once from the API (roles, skills...) | extend `ListResourceStore<T>` | `lib/externalStore.ts` |
| A list the event bus keeps current, shared by every view (one fetch, one bus subscription) | extend `BusListStore<T>` (`refetchOn`, `load`, `loadShared`, `refresh`, `poll`, `patch`, `onBusEvent`, `onLoaded`); test with `fakeEventBus` | `lib/busListStore.ts` |
| The section lists: topic tree and collections, chats, agents, live sessions, workflows, fired reminders | `topicTreeStore`, `collectionListStore`, `chatListStore`, `agentListStore`, `liveSessionStore`, `workflowListStore`, `reminderListStore`; controllers keep only selection and UI state | `lib/topicStores.ts`, `lib/chatListStore.ts`, ... |
| A conversation's composer draft and unsent attachments, shared by its copies in panes side by side | `useComposerInput({ draftKey })`, `usePendingAttachments` over `composerDraftStore` (`retain` counts the mounted copies; the last one deletes unsent uploads); uploads go through `uploadDraftFiles`; the pending rewind (cut, undo timer) is per conversation too: `rewindStore`, read by `useRewind` | `lib/composerDraftStore.ts`, `lib/draftUploads.ts`, `lib/rewindStore.ts` |
| Upload an image a model can take (shrunk to 2048 px, HEIC converted, EXIF dropped); every attachment upload goes through it | `shrinkImage(file)` | `lib/imageDownscale.ts` |
| A resizable panel | `useResizableWidth` / `useResizableHeight` / `useResizableBox` + `components/ResizeHandle.tsx` | `lib/` |
| A new kind of resize or a value persisted in localStorage | `usePersistedState`, `useMouseDrag`, `clamp` | `lib/resizeCore.ts` |
| Hover hints | `data-tooltip="..."` (not `title`) | `components/Tooltip.tsx` |
| The logo in any colour, as a data URL (one fetch per colour) | `useTintedLogo(color)`, `instanceLogoStore`; the colour the app shows for an instance: `instanceColor(name, color)` | `lib/instanceLogoStore.ts`, `lib/instanceIdentity.ts` |
| A page in a pywebview window (Precursor Manager, the quick prompt): wait for its bridge, try it with `?fake` | `watchPywebview`, `bridgeSource`, `errorMessage` | `lib/pywebviewBridge.ts` |
| A global shortcut as text: record it from a key press, write it the OS's way | `recordShortcut`, `shortcutLabel` | `lib/globalShortcut.ts` |
| Insert text at the caret of a controlled text area (Alt+Enter's newline) | `insertAtCaret`, `spliceText` | `lib/caretInsert.ts` |
| Close a modal on Escape | `useEscapeKey(onClose)` | `lib/useEscapeKey.ts` |
| A dialog that moves focus in, keeps Tab inside and gives focus back on close; a dialog under another one, out of reach | `Modal` `manageFocus` (over `useDialogFocus`), `Modal` `inert` | `components/Modal.tsx`, `lib/useDialogFocus.ts` |
| A confirmation dialog | `useConfirm()` | `components/ConfirmDialog.tsx` |
| A dropdown | `Select` | `components/Select.tsx` |
| Where an agent or a workflow step runs: this gateway, or a satellite and a folder there (#703); its header chip | `RunOnPicker`, `RunOnChip` over `useRunOnChoices`; pure helpers `lib/runOn.ts` (`runOnError`, `runOnOf`); an agent's move `useAgentRunOn` | `components/agent/RunOnPicker.tsx`, `lib/runOn.ts`, `lib/agentHost.ts` |
| A "⋯" menu of secondary actions (a toolbar that folds on a phone, a screen's less common actions) | `OverflowMenu` (`items`, `buttonClassName` to match the toolbar) | `components/OverflowMenu.tsx` |
| An async action with a busy flag and an inline error | `useBusyAction()` | `lib/useBusyAction.ts` |
| A "Copied!" style feedback that clears itself | `useFlash(ms)` | `lib/useFlash.ts` |
| Something app-wide (once per window): a modal, a global shortcut, a window listener, a single store callback | `AppShell`; a workspace opens its panels through `useShell()` (`openPalette`, `openSettings`, `openArchive`) | `components/shell/AppShell.tsx`, `components/shell/shellContext.ts` |
| Per-view state (section, selection, a section controller, sidebar or main pane) | `TabWorkspace`: state in `useWorkspace`, controllers in `useSectionControllers`, navigation in `workspaceActions.ts` | `components/shell/` |
| Act on the view the user is looking at from app-wide code (palette, shortcuts, read sync, notifications, an app-level window event) | `workspaceRegistry.dispatch((ws) => ...)` on the active workspace's `WorkspaceHandle`; a no-op when none is active. Add the action to `WorkspaceHandle` and `useWorkspaceHandle` rather than a `window` listener in a controller | `lib/workspaceRegistry.ts`, `components/shell/workspaceHandle.ts` |
| Fire an app-level open event from any component | `openTopic`, `openChat` (`sideChats.ts`), `openStepPlan` (`stepPlans.ts`), `openWorkspaceFile` (`workspaceLink.ts`), `precursor:open-agent`, `precursor:message-jump`; `useWorkspaceEvents` routes them to the active workspace; a discussion retries its jump through `MessageJumpContext` | `lib/useWorkspaceEvents.ts`, `lib/messageJump.ts` |
| Name who wrote a message of a given `Message.kind` (label and icon above the bubble), e.g. a plugin's `jarvis.voice`; whether a row opens a turn | `registerMessageKind`, `senderOf`, `opensTurn` (backend: `opens_turn`, `is_plugin_kind` in `models/message.py`) | `lib/messageKinds.ts` |
| A bubble's author (corner icon, coloured edge, badge) from its role and kind, and which replies a kind's `replyBadge` reaches | `authorOf`, `replyBadges` (pure), `useReplyBadges`; drawn by `AuthorIcon` / `useAuthorEdge` | `lib/messageAuthors.ts`, `components/MessageAuthor.tsx` |
| The signed-in persona (name, GitHub avatar, proxy initials), one read per window | `useMe()` (`meStore`), `personaOf`; drawn by `PersonaAvatar` | `lib/meStore.ts`, `components/PersonaAvatar.tsx` |
| A conversation's place among sub-sessions (its parent, its children and their status), kept current by the bus | `useSubSessions(publicId)`; the strip above the composer: `SubSessionStrip`; pure helpers: `lib/subSessions.ts` | `lib/subSessionStore.ts`, `components/SubSessionStrip.tsx` |
| Show a chat outside the Chats section, by public id, with the full chat view (no route of its own); a plugin's strip above any composer, its send override and its toolbar buttons | `ChatView` over `useEmbeddedChat(publicId)`; `registerComposerPlugin` (`composerPluginStore`), strips rendered by `ComposerPluginStrips` in `ComposerNotices`, sends through `handOffDraft`, `actions` by `ComposerPluginActions` in the `Composer`'s `toolbarActions` (`composerActionsFor`, `runComposerAction`); a fresh error boundary per re-registered component: `identityKey` | `components/ChatView.tsx`, `lib/useEmbeddedChat.ts`, `lib/composerPlugins.ts`, `lib/composerHandOff.ts`, `lib/composerActions.ts`, `lib/identityKey.ts` |
| The questions MCP servers wait on (elicitation), shared by the cards, the tab dots and the notifications | `elicitationListStore` (`answer`), `elicitationsOf`; cards: `ElicitationCards` in `ComposerNotices`; the form: `elicitationForm` | `lib/elicitationStore.ts`, `lib/elicitationForm.ts`, `components/ElicitationCards.tsx` |
| A desktop notification (a reply, an approval, a fired reminder, a workflow outcome) | `useAppNotifications` (called once by `AppShell`): a bus subscription and the list stores' `onLoaded` hooks, reading the setting when it fires; never from a controller, which every mounted view runs | `lib/appNotifications.ts`, `lib/notifications.ts` |
| Agent timeline rows, exchanges and folds | `buildRows`, `buildCockpitTimeline` | `lib/agentWorkflow.ts`, `lib/agentCockpitTimeline.ts` |
| The window's tabs, in panes side by side: open, open to the side, activate, close, reopen, focus a pane; each tab's route source; status dots; mounted tabs | `getTabsStore()` (`open`, `openToSide`, `split`, `moveToPane`, `activate`, `focusPane`, `panes`, `source(id)`, `activeSource`, `findTarget`, `report`) over the pure helpers in `lib/panes.ts` (panes, focus, reopen with pane hints, `mountedPaneIds`) and `lib/tabs.ts` (one pane's list, dedupe by `targetKey`); `useTabs()`, `tabStatus` (one dot per target: `statusTargetKey`) | `lib/tabsStore.ts`, `lib/panes.ts`, `lib/tabs.ts`, `lib/tabStatus.ts`, `components/tabs/` |
| Know whether this view's tab is focused (gate window/document key and pointer handlers, Escape, save) or on screen in any pane (polling, refresh, mark-read) | `useIsActiveTab()` (focused), `useIsVisibleTab()` (visible); the tab's id: `useTabId()`; is a dialog on screen: `isModalOpen()` | `lib/tabContext.ts`, `lib/openModal.ts` |
| A polling timer in a workspace (paused while its tab is hidden) | `useTabInterval(fn, ms, enabled)` | `lib/useTabInterval.ts` |
| Open an item in a background tab: ⌘/Ctrl-click and middle click on a row that isn't a link, the "Open in new tab" menu row | `newTabClickProps(url, onSelect)`, `openInNewTabItem(url)`, `openInBackgroundTab(url)` | `components/tabs/openInNewTab.ts` |
| Drag-reorder a row of items (tabs, sidebar sections), or drag between rows sharing a `DragGroup` (each pane's tab bar, the pane edge zones) | `useDragReorder(onMove, axis, group?)` (`props`, `trailing`, `dropSide`); tab drops: `tabDrag`, `barDropIndex`, `edgeZones`, then `tabsStore.moveToPane` | `lib/useDragReorder.ts`, `lib/tabDrop.ts` |
| A keyboard shortcut: declare it in the registry (keys, help text, matcher), test it with `matchesShortcut(id, e)`; the help dialog lists it. A plugin's: `registerShortcut` (matchers from `modKey` / `bareKey`), run by the one dispatcher `AppShell` mounts, after core's (core wins: `reservedCoreKey`; collisions warned once); its help group: `pluginShortcutGroups` | `SHORTCUTS`, `matchesShortcut`, `shortcutGroups`, `coreShortcutFor`; `registerShortcut`, `pluginShortcutFor`, `usePluginShortcuts` | `lib/shortcuts.ts`, `lib/pluginShortcuts.ts`, `lib/usePluginShortcuts.ts` |
| A bare-key shortcut that must not fire while typing | `isTypingTarget(e)`; the `t` tab sequence: `leaderStep` | `lib/typingTarget.ts`, `lib/tabLeader.ts` |
| Live speech capture that outlives its view (one at a time), its state and stop action | `liveCaptureStore` / `useLiveCapture()`; the Live view's handle is `useConversationTranscriber` | `lib/liveCaptureStore.ts`, `lib/liveCaptureSession.ts` |
| The M365 agenda (WorkIQ) and its Past / Current & upcoming list; hide M365 surfaces when WorkIQ is off | `useAgenda()`, `MeetingAgendaList`, `useM365Enabled()` | `lib/useAgenda.ts`, `components/MeetingAgendaList.tsx`, `lib/settingsStore.ts` |
| A workspace bar's folder buttons (copy path, VS Code, Change folder…); reload every view's workspace list after a change it can't see | `WorkspaceFolderButtons`, `MissingFolderBanner`; `workspaceChanges.emit()` / `useWorkspaceChanges` | `components/WorkspaceFolder.tsx`, `lib/workspaceChanges.ts` |
| Follow a workspace path that may have moved (a canvas fence, a deep link) | `useResolvedPath`, `useFollowMovedFile`, `resolveWorkspacePath` | `lib/workspaceRedirects.ts` |
| Show a conversation canvas, or render a workspace file's preview | `CanvasBlock` (```canvas fence), `parseCanvasRef`, `WorkspaceFilePreview`, `workspaceFileTypes` | `components/CanvasBlock.tsx`, `lib/canvas.ts`, `components/WorkspaceFilePreview.tsx` |
| A settings tab whose form is a slice of the settings, saved as the changed fields | `usePickedSettings(pick, changed)`; a labelled checkbox: `SettingToggle` | `components/settings/usePickedSettings.ts`, `components/settings/SettingToggle.tsx` |
| A plugin section's or settings page's labels, renamed at runtime (`updateSection`, `updateSettingsPage`, a repeat `registerSection`) | `sectionChanges` / `registeredSections()` and `settingsPageChanges` / `registeredSettingsPages()` (read with `useSyncExternalStore`, as `AppShell` and `useSettingsCategories` do); `sectionLabel(mode)` for a label read during render inside a workspace (it re-renders from `useShell()`) | `lib/plugins.ts`, `lib/sections.ts` |
| A plugin's surface that stays on screen across navigation (a mini player) | `registerOverlay` (`OverlayHost`, built by `overlayHost`), mounted once by `AppShell` through `PluginOverlays` | `lib/plugins.ts`, `lib/overlayHost.ts`, `components/shell/PluginOverlays.tsx` |
| Hand a plugin's component or callback a host that opens a section, topic, chat or agent (overlays, quick actions, composer strips and actions) | `useOverlayHost()` in a component, `overlayHost(section)` elsewhere; the opening alone: `pluginOpeners` | `lib/useOverlayHost.ts`, `lib/overlayHost.ts` |
| A tile in the floating quick actions (core's "New …" tiles, a plugin's `registerQuickAction`): the merged, ordered list and a guarded `run` | `dockActions`, `runQuickAction`; rendered by `QuickActions` | `lib/quickActions.ts`, `components/QuickActions.tsx` |
| A plugin's button on a message's action bar (after the copy buttons, every topic and chat): the store, which ones a message shows, a guarded `run`; the icon button shared with composer actions | `registerMessageAction` (`messageActionStore`), `messageActionsFor`, `runMessageAction`; rendered by `MessagePluginActions` through `TranscriptMessage`'s `conversation`; `PluginActionButton` | `lib/messageActions.ts`, `components/MessagePluginActions.tsx`, `components/PluginActionButton.tsx` |
| Mount a plugin's component so a throw hides it instead of taking its host down | `PluginBoundary` (`what` names it in the console; `fallback` shows instead of nothing, as a failed settings page's message does; key it with `identityKey` for a fresh try) | `components/PluginBoundary.tsx` |
| A banner shown above every section | add it to `AppBanners` | `components/AppBanners.tsx` |
| A settings tab | a component in `components/settings/` taking `{ s }` from its own `use<Tab>Settings` hook, called in `SettingsPanel` (only the active tab is mounted); the hook returns a `SettingsSection` (`hydrate`, `payload`, `snapshot`, `onSaved`) that `useSettingsForm` merges into the one Save and the unsaved-changes check; a plugin page on `usePluginSettings` joins them through `PluginSettingsScope` (its draft held by `PluginDrafts`) | `components/settings/settingsSection.ts`, `components/settings/useSettingsForm.ts`, `lib/pluginDrafts.ts` |

Conventions that keep this reusable:

- A list more than one view reads lives in a store, not in a controller's
  `useState`. The bus drops this window's own events, so a change made here
  updates the store directly (`load()` or `patch()`) for every reader to see.
- Several workspaces may be mounted at once (tabs, #538), each in its own
  `RouteSourceProvider` on its tab's source (`tabsStore.source(id)`). A
  hidden tab stays fully mounted, effects and streams included; it is only
  hidden (`hidden` + `inert`). So a window or document key/pointer handler in
  a workspace checks `useIsActiveTab()`, the window title comes from the
  active tab only, and a lookup by id or selector in the document stays inside
  its own tab or skips hidden elements (`isModalOpen`). `tabs_max_mounted`
  bounds how many stay mounted. `scripts/check_tabs_keepalive.js` checks a
  switch on the demo. Anything that must exist once per window (a modal,
  a window listener, a notification) lives in `AppShell`; a workspace reaches it through `useShell()`, and the shell
  reaches the active workspace through `workspaceRegistry`, never a raw
  `window` listener in a controller.
- Tabs sit in panes side by side (#546). Only the focused pane's tab is
  "active" (`useIsActiveTab()`, the registry's active workspace, the address
  bar); a tab on screen in another pane is "visible" (`useIsVisibleTab()`,
  `workspaceRegistry.visible()`), so it polls and reads but takes no keys.
  Each pane is a column of one grid (its tab bar on top, then its tab's
  workspace with that tab's own sidebar), so nothing in a workspace knows
  about panes. The workspaces of all panes are one keyed list in a stable
  order, each placed in its pane's column, so `tabsStore.moveToPane` moves a
  tab without remounting it. The
  same target may be open in two
  panes: state shared by conversation belongs in a store keyed by it, not in
  a panel's `useState`. `scripts/check_tabs_split.js` checks the main flows.
- A component holds layout; state and effects that are more than a few lines
  go in a `use*` hook in `lib/` (or next to the component when only it uses
  them).
- Pure logic (parsing, formatting, tree walks) lives in a `lib/` module with no
  React import, and gets a `*.test.ts` next to it.

## API types

The backend's Pydantic schemas are the single source of truth for API shapes.
`make api-types` turns the app's OpenAPI schema into
`frontend/src/lib/generated/apiTypes.ts`; CI fails when that file is stale.
After changing a schema or a route's `response_model`, regenerate and commit.
The same file holds `Operations`, every route's path and query parameters,
request body and response type, keyed by `"METHOD /path"`; `call()` in
`lib/apiClient.ts` reads it, so a renamed route, param or field fails the
frontend typecheck instead of failing at runtime. A route whose response is
still a `dict[str, Any]` comes back as `Record<string, unknown>`; `api.ts`
wraps those calls in `untyped<T>()` until the backend declares a model.
Never edit the generated file; hand-write types in `types.ts` only for
frontend-only shapes.

## Limits and the quality ratchet

New code must stay under these limits. Existing code that exceeds them is
recorded in `scripts/quality_baseline.json` and may only shrink
(`make ratchet`, details in `CONTRIBUTING.md`).

| Limit | Value |
| --- | --- |
| File length (`.py`, `.ts`, `.tsx`) | 800 lines |
| Python function | complexity 15, 15 branches, 60 statements |
| TypeScript function | complexity 15, 150 lines, nesting depth 4 |
| Duplication | no new copy-pasted block of 8+ lines |
| JSON responses | always a declared model |

When you are about to cross a limit, split along the existing seams: a
component per tab or section, a hook per concern, a service module per
responsibility, a `precursor_tools` module per tool group.

---
title: MCP (tools both ways)
---

# MCP — tools both ways

Precursor is both an MCP **client** (attach tool servers to chats, topics and
agents) and an MCP **server** (expose your conversations to VS Code, CLI agents
and other hosts). [Model Context Protocol](https://modelcontextprotocol.io) is
the open standard for connecting AI apps to tools and data. Internals live in
the [MCP reference](/reference/mcp).

<Screenshot src="/screenshots/mcp-settings.png" alt="The MCP settings tab with toggles for built-in tool servers" caption="Settings → MCP — pick which Precursor capabilities to serve (with Select all / Unselect all), then toggle built-in tool servers per turn." />

## As a client — attaching tool servers

Toggle servers in **Settings → MCP servers**. Enabled servers are opened per
turn and their tools are offered to the model inside the
[streamed tool loop](/reference/architecture#request-flow-streamed-chat).

| Server | What it does |
| --- | --- |
| `github` | GitHub issue/PR/repo operations. |
| `fetch` | Fetch web content and make arbitrary HTTP requests. |
| `playwright` | Drive a real browser with a persistent profile, so it can reach **authenticated** pages ([below](#playwright-authenticated-scraping)). Needs Node.js (`npx`). |
| `drawio` | Author native `.drawio` diagrams into a workspace ([below](#draw-io-diagrams-as-files-not-pictures)). |
| `cmd-runner` | Run bash / python / node in a [Docker jail](/features/command-runner). Needs Docker while the jail is on. |
| `workiq` | Microsoft 365 (mail, calendar, …): read-only locally, or read/write via the hosted preview. |
| `workiq-teams`, `workiq-user`, `workiq-planner`, `workiq-word`, `workiq-excel` | Teams, directory, Planner, Word and Excel via [Agent 365](#agent-365-workiq-teams-and-workiq-user). |
| `precursor` | Precursor's own data ([as a server](#as-a-server-exposing-your-conversations)). |

Enabling a server runs a host-dependency **preflight** (Docker, `npx`). With the
`workiq` server off, Microsoft 365 surfaces elsewhere in the app (the meeting
agenda, Teams transcript import) are hidden.

You can add **your own** servers (stdio or streamable HTTP). Plugins can
contribute servers too, such as Kanban's `kanban.board`. A stdio server you add starts
in its own [working folder](/features/storage#working-folders),
`<data dir>/work/mcp/<server>-<hash>/`, so a relative path in its arguments or in
the files it writes resolves there; give absolute paths for anything
elsewhere. An HTTP server can be
on another machine: an [always-on gateway](/features/gateway) uses one to reach
a laptop's tools.

::: tip Narrow the catalogue per workflow step
Enabling a server here offers it to everything. A
[workflow](/features/workflows/steps#picking-which-tool-servers-a-step-gets) step can
name the handful of servers it may use.
:::

### Servers that sign in with Entra ID

For an organisation MCP server that wants a Microsoft Entra ID token instead of
an API key, Precursor can use your **Azure CLI** sign-in:

1. In **Settings → MCP servers**, add an HTTP server and paste its URL. On
   leaving the field (or with **Detect**), Precursor reads the server's OAuth
   metadata and, for an Entra-protected server, sets **Authentication** to
   **Entra ID (Azure CLI)** with the **tenant** and **resource** filled in.
2. Save and enable. Each request carries a token from
   `az account get-access-token --tenant <tenant> --resource <resource>`, cached
   and renewed before it expires. Agent sessions get the same token.

If no token can be had, the server card says what to do: run the
`az login --tenant … --scope <resource>/.default` command shown in the editor,
fix the tenant, or ask the server's owners for access. This only works for
servers that accept the Azure CLI as a client, and the tenant must be the
server's (a token from another tenant is rejected).

HTTP servers that need no headers (for example Microsoft Learn) can also be
attached to agent sessions.

### Servers that sign in with OAuth

Most hosted MCP servers expect you to sign in in a browser with OAuth 2.0.
Precursor runs that sign-in itself, the same flow as
[WorkIQ's](#signing-in-to-workiq-and-agent-365), with a client you register with
the provider, or one the provider registers for Precursor itself:

1. If the provider registers clients itself (see
   [below](#without-a-client-id)), skip this step. Otherwise register an OAuth
   client with the provider (a "desktop" or "web" app) and add the **redirect
   URI** the editor shows, `http://localhost:12810/callback` by default, exactly
   as written.
2. In **Settings → MCP servers**, add an HTTP server, set **Authentication** to
   **OAuth sign-in**, and fill in:
   - **Client ID**, and the **client secret** if the provider issued one. The
     secret is stored with the server and never shown again: leave the field
     empty to keep it, or **Remove** it. Leave the client ID empty for a
     provider that registers Precursor itself.
   - **Scopes**, space-separated. Empty asks for what the server advertises.
   - **Extra authorization parameters**, added to the sign-in URL as they are
     (`client_id`, `redirect_uri`, `response_type`, `scope`, `state`,
     `resource` and the PKCE parameters are the flow's own and can't be
     overridden).
   - **Authorization server**, optional: for a server that advertises none in
     its OAuth metadata, or to pin the sign-in to one server. Once set, sign-in
     and renewal only ever go there, whatever the MCP server advertises.
3. Save, enable, then use **Sign in** on the server's card. A browser window
   opens on the provider's sign-in page; once you approve, the tokens are stored
   and renewed in the background before they expire.

When a token can't be renewed (revoked, or the provider issued no refresh
token), the server moves to **Sign in** and the usual banner asks you, also for
a server that only refuses a tool call: some servers list their tools without a
token and ask for one only when a tool is used. Automatic re-authentication
(the invisible pass and the self-opened browser) stays reserved for WorkIQ;
your servers always wait for your click.

Changing the client ID, the server URL or the authorization server forgets the
stored sign-in, and the stored secret unless you enter one again; changing the
scopes keeps the sign-in until you sign in again.

#### Without a client ID

Some providers (Notion's and Linear's hosted servers, for instance) let an app
register its own OAuth client (dynamic client registration, RFC 7591). Leave
**Client ID** empty and the first **Sign in** registers Precursor with the
provider's authorization server, with the redirect URI above, then signs you in
as usual. The registered client is stored with the sign-in, its secret included
when the provider issues one; no screen or API shows it, and every later sign-in
and renewal uses it again.

- Only a sign-in you start registers a client: a server waiting for one shows
  **Sign in** and registers nothing in the background.
- A provider that publishes no registration endpoint refuses the sign-in with a
  message asking for a client ID. Google doesn't offer registration: use a
  client of your own (example below).
- If the provider forgets the registration (it answers `invalid_client` when the
  token is renewed), Precursor drops it with its tokens and the next **Sign in**
  registers again.
- The registration asks for the scopes you configured. Adding scopes it
  doesn't cover, clearing them, or changing the redirect port registers again
  at the next **Sign in**; until then the current sign-in keeps renewing.
- Entering a client ID later, changing the URL or the authorization server, or
  deleting the server forgets the registration with the sign-in.

#### One sign-in for several servers

Servers that take tokens from the same client and authorization server (Google's
Gmail, Drive and Calendar servers, say) can share one sign-in: you sign in once
for all of them, Precursor asks for their scopes together, and a sign-in that
lapses raises one prompt for the whole group. The server cards show which server
carries the **Sign in** button for the group.

The **Sign-in** choice of each OAuth server decides:

- **Automatic** (the default): servers with the same **client ID** and the same
  **authorization server**, both entered, share one sign-in. Both must be
  entered: the authorization server pins where the tokens come from, so a token
  never reaches a server whose sign-in would have gone elsewhere. A server with
  no authorization server entered, or one that registers its own client, keeps
  its own sign-in.
- **Same sign-in as** another server: signs in with that server's client,
  authorization server and tokens, and adds its own scopes to them. That
  server must sign in with OAuth with its authorization server entered, and not
  use another server's sign-in itself; if it stops qualifying (changed to
  another authentication, its authorization server cleared), the link goes
  back to **Automatic**.
- **Its own sign-in**: never shares, even with a server using the same client.
  Use it for a provider that issues a token for one server only.

A client secret entered on one server of an automatic group holds for the whole
group, so a new one replaces the old for all of them. A server with no scopes of
its own asks for the group's. When a server joins,
or a member's scopes grow, beyond what the stored sign-in was granted, the
group is asked to **Sign in** again (one prompt for all of them). A sign-in stays stored
while a server uses it: deleting one server of the group keeps it for the
others. Deleting a server that others use with **Same sign-in as** sets them
back to **Automatic**. A server that already had a sign-in of its own when it
joins a group brings its tokens along if the group has none yet.

All your OAuth servers share the one redirect port, so their sign-ins run one at
a time: starting one cancels another still waiting for its browser window, and
a sign-in in another Precursor instance on the same machine makes this one
report the port as busy. Set
[`PRECURSOR_MCP_OAUTH_REDIRECT_PORT`](/reference/configuration) to give an
instance another port, and register that URI too.

::: details Example: Google Workspace
Google's [remote MCP servers](https://developers.google.com/workspace/guides/configure-mcp-servers)
(one per product: `https://gmailmcp.googleapis.com/mcp/v1`,
`https://drivemcp.googleapis.com/mcp/v1`, `https://calendarmcp.googleapis.com/mcp/v1`,
…) sign in against `accounts.google.com` with a client you create in the Google
Cloud console:

1. In **APIs & Services → Credentials**, create an **OAuth client ID** of type
   **Web application** with the redirect URI above (a **Desktop app** client
   also works: Google accepts any loopback port for it). Enable the product's
   MCP API in the same project.
2. Add the server with its URL, the client ID and secret, the product's scopes
   (for Gmail, `https://www.googleapis.com/auth/gmail.readonly` to read, plus
   `https://www.googleapis.com/auth/gmail.send` to send; see Google's page for
   each product), and two extra parameters: `access_type` = `offline`
   and `prompt` = `consent`. Without them Google issues no refresh token, and
   you would sign in again every hour.
3. Enter `https://accounts.google.com` as the **Authorization server**: every
   Google server you add with the same client then shares one sign-in (or pick
   **Same sign-in as** the first one).
4. Save, enable, **Sign in**.

Google's servers ask you to confirm before they send a mail or delete
something: the question shows as a [card](#when-a-server-asks-you-something)
in your conversation. They keep no session, so Precursor speaks MCP's
[stateless revision](#servers-that-keep-no-session) with them.
:::

### Tools loaded on demand

Large servers (GitHub, Azure, Teams…) can add hundreds of tools and ~100k tokens
of schemas to every request. By default a chat or topic turn sends only:

- tools the system prompt refers to (e.g. step-plan tools);
- every tool of a server ticked **always load** in **Settings → MCP servers**;
- tools the conversation called recently.

Every other enabled tool is listed **by name only** in the system prompt. The
model calls `search_tools` (exact names or a keyword query) and the matches
become callable from its next step. A small catalogue is sent whole.

Turn **Load tools on demand** off in **Settings → MCP servers** to send every
definition every time. Workflow step assessments always get their full tool
list. To cut the GitHub server's size at the source, trim
`PRECURSOR_GITHUB_MCP_TOOLSETS`.

### Startup and the first prompt

Each server's tool list is stored after a successful connect, so the model is
offered tools before anything reconnects. Shortly after startup, enabled servers
are **warmed in the background**, one at a time; servers that need an
interactive sign-in are skipped. Tune with `PRECURSOR_MCP_WARMUP_*`
([configuration](/reference/configuration#mcp-tool-servers)).

### Calls side by side

Every conversation shares one session per server. Calls to an **HTTP** server
run side by side, up to `PRECURSOR_MCP_HTTP_MAX_CONCURRENT_CALLS` at once (4 by
default, at most 16), so a slow call, or one waiting on
[your answer](#when-a-server-asks-you-something), doesn't hold up the others.
Set it to `1` for a server that can't take parallel requests: calls then go
one at a time, as they do to a **local (stdio)** server. Precursor's own server
and [satellites](/features/gateway#how-a-satellite-behaves) take calls side by side without a limit.

When a call finds its session dropped, that call is retried once on a new
session (see [when a remote server drops mid-turn](#when-a-remote-server-drops-mid-turn)).
The other calls already sent on the old session end there: they are neither
cut nor sent again because of it. Only the calls it hadn't sent yet move to the
new session. A server that signs you in with OAuth and answers a call with
plain JSON rather than a stream still takes those calls one at a time: the
sign-in holds the session until each answer arrives.

### Servers that keep no session

Precursor connects to every server with MCP's `initialize` handshake, where it
says what it can do (answer [questions](#when-a-server-asks-you-something),
for one). A remote server that keeps no session between requests (it sends no
`Mcp-Session-Id`, as Google Workspace's servers do) has forgotten that by the
next request. When such a server offers MCP's **stateless revision**
(2026-07-28, `server/discover`), Precursor switches to it: what it can do then
travels with every request, and the server asks its questions by ending the
call with them. A server that keeps a session stays on the handshake, where
it can ask in the middle of a call.

What each server speaks is remembered until Precursor restarts, so the extra
request is paid once. Local (stdio) servers and satellites always use the
handshake. Set `PRECURSOR_MCP_STATELESS_PROTOCOL=false` to keep every server
on the handshake.

### When a server can't be reached

An enabled server that fails to connect (it is down, its command is missing, or
it hangs) is **not waited for again on every turn**. After a failed connect,
turns report it unavailable at once with its last error and still offer its
stored tools, so calling one of them tries to connect right then. The first
turn 30 seconds after the failure retries it in the background (then after
doubling intervals, up to 10 minutes); once it connects, the next turn uses it.
Editing the server, re-enabling it, reloading its tools in **Settings → MCP
servers** or signing in to GitHub again tries it straight away.

### When a remote server drops mid-turn

A remote 404 (`Session terminated`), any 5xx, or a dropped socket recycles the
session and **retries the call once**. If that fails too, the model is told the
endpoint is down and to report it rather than guess. Error messages carry the
HTTP status (`… (HTTP 502)`).

::: tip Re-authenticating will not help here
**Re-authenticate** swaps a credential. When the endpoint returns 404s or 502s
the credential is fine.
:::

### Playwright — authenticated scraping

`playwright` runs Microsoft's
[`@playwright/mcp`](https://github.com/microsoft/playwright-mcp) (pinned to
`0.0.83`) so the model can navigate, read the **rendered** page and take
screenshots — what `fetch` (raw HTTP, no session) can't do for JS-rendered or
login-gated pages.

- **Browser:** Microsoft Edge by default, so it can use the corporate Edge SSO.
  Change it in **Settings → MCP servers → Playwright browser** or
  `PRECURSOR_PLAYWRIGHT_BROWSER` (`chromium` on machines without Edge).
- **Profile:** `@playwright/mcp`'s shared profile by default, so existing
  sign-ins carry over. The browser opens headed: sign in once, later turns reuse
  the session. `PRECURSOR_PLAYWRIGHT_PROFILE_DIR` pins an isolated profile.

::: warning Trusted, local use
The persistent profile stores a live authenticated session on disk, and headed
sign-in needs a display. Treat it like the host-mode
[command runner](/features/command-runner): single-user, trusted machine only.
:::

### draw.io — diagrams as files, not pictures

`drawio` writes native **`.drawio`** files (mxGraph XML) into a
[workspace](/features/workspaces), inside its sandbox. They diff in git, open in
draw.io, and are editable in Precursor
([Editing diagrams](/features/workspaces#editing-diagrams)).

| Tool | What it does |
| --- | --- |
| `list_workspaces` | Find the `workspace_id` to write into. |
| `search_shapes` | Find real product icons (~700 verified Azure shapes) and their style strings. |
| `list_shapes` | Generic shape / colour / edge presets. |
| `create_diagram` | Build a laid-out diagram from nodes, edges and (nestable) groups. |
| `write_diagram_xml` | Escape hatch: write raw mxGraph XML (validated). |
| `read_diagram` | Read a diagram back to edit it. |

Describe the graph and the server computes the layout. `groups` nest via their
own `group` field (region → VNet → subnet → resource):

```text
create_diagram(
  workspace_id = 1,
  path         = "docs/hub-spoke",            # .drawio is appended for you
  direction    = "horizontal",
  groups       = [{"id": "hub",   "label": "Hub VNet — 10.0.0.0/16", "color": "blue"},
                  {"id": "fwsub", "label": "AzureFirewallSubnet",    "group": "hub"},
                  {"id": "spoke", "label": "Spoke 1 — Production",   "color": "green"}],
  nodes        = [{"id": "fw",  "label": "Azure Firewall", "shape": "networking/firewalls", "group": "fwsub"},
                  {"id": "app", "label": "App Tier",       "shape": "compute/vm-scale-sets", "group": "spoke"}],
  edges        = [{"source": "fw", "target": "spoke", "label": "VNet peering"}],
)
```

- `shape` accepts free text (`"azure firewall"`); the result reports what it
  matched.
- `color` tints plain shapes only, never catalogue icons.
- Any preset field also takes a raw mxGraph style (AWS, UML, BPMN…).
- Output is deterministic; existing files are kept unless `overwrite=true`.

### Signing in to WorkIQ and Agent 365

`workiq` has a **preview** toggle: off runs the local stdio launcher (read-only
`ask`); on uses the hosted, OAuth-protected endpoint with full read **and
write**. Sign-in is a browser flow, surfaced by an inline banner when needed.

- A turn never waits on a stale credential it doesn't use. Sign-in is asked for
  only when the model calls a tool on that server; if it doesn't happen, the
  call fails explicitly.
- Tokens are refreshed silently before they expire (a quarter of the token's
  lifetime ahead, at least five minutes). When several credentials lapse at
  once you get **one prompt**.
- Credentials of servers you haven't used for 6 hours stop being kept warm.
- Servers sharing a credential share the sign-in button: the others read
  `signs in with WorkIQ Teams`.

Tune with the `PRECURSOR_WORKIQ_*` settings
([configuration](/reference/configuration#mcp-tool-servers)). How the refresh
works is in the [MCP reference](/reference/mcp#workiq-and-agent-365-credentials).

#### When a sign-in prompt needs explaining

Collect the browser and backend traces of every sign-in decision, redacted, on
your clipboard, from the browser console:

```js
await precursorWorkiqAuthReport()
```

The backend side is also at `GET /api/mcp/auth/diagnostics` and logged on the
`precursor.mcp.auth` channel (`PRECURSOR_WORKIQ_AUTH_LOG_LEVEL`, default
`debug`). Details: [Auth diagnostics](/reference/mcp#auth-diagnostics).

<!-- The anchor is pinned: it predates the Planner/Word/Excel servers and is
     linked from the changelog and released docs. -->
### Agent 365: the hosted `workiq-*` servers {#agent-365-workiq-teams-and-workiq-user}

| Server | Covers |
| --- | --- |
| `workiq-teams` | Teams: chat and channel messages, members, presence, files. |
| `workiq-user` | Directory: profiles, managers, direct reports. |
| `workiq-planner` | Planner: plans, tasks and goals. |
| `workiq-word` | Word: create a document, read it, add and reply to comments. |
| `workiq-excel` | Excel: create a workbook, read it, add and reply to comments. |

- **One sign-in covers all five.** The WorkIQ preview is a separate credential.
- **They need your tenant GUID** (`common` / `organizations` are rejected).
  Resolved from **Settings → MCP servers → Microsoft 365 tenant**, then
  `PRECURSOR_WORKIQ_TENANT_ID`, then auto-discovered from a WorkIQ preview
  sign-in. Until known, the entries say they are unconfigured.

::: tip Why not `workiq-productivity` (or `-mail`, `-files`, `-sharepoint`)?
Those sit behind a second Entra resource (`invalid_audience` with the shared
credential), and the hosted `workiq` preview already covers mail, calendar and
files. Microsoft's `workiq-productivity` *plugin* is a set of prompt skills, not
a server.
:::

### When a server asks you something

A server may stop in the middle of a tool call to ask the user (MCP
*elicitation*). Google Workspace's servers, for example, ask before they send
a mail or trash a file. Precursor tells every server it can be asked, and
shows the question as a card above the composer of the conversation whose turn
made the call, in every tab and pane showing it, with the tab's waiting dot
and a desktop notification when the window isn't focused.

- **A form:** the card shows the server's message and the fields it asked for
  (text, numbers, yes/no, choices). **Submit** sends the answer, **Decline**
  refuses, **Cancel** dismisses it without answering. The server gets exactly
  that, and the call goes on.
- **A link:** the card shows the site's address. **Open** opens it in a new tab
  and lets the call go on. When a call fails until you go through a page (a
  consent, a payment), the card has **Open** and **Done**: the call is retried
  once, when you click **Done** or the server says the step is complete.

The card always names the server that asks: its text is the server's, never
Precursor's. Don't type passwords or keys into a form; a server that needs one
should send you to its own page.

The server holds its call open while it waits, so a question doesn't survive a
restart and isn't kept like an [approval](/features/approvals). It is
cancelled after `PRECURSOR_MCP_ELICITATION_TIMEOUT_SECONDS` (4 minutes by
default), or as soon as you press **Stop**. Other conversations' calls to an
HTTP server go on meanwhile (see [calls side by side](#calls-side-by-side));
a local (stdio) server takes one call at a time, so its other calls wait until
the question is answered or cancelled.

A server on MCP's [stateless revision](#servers-that-keep-no-session) asks
the same way, through the same card. It ends the call with its question, and
Precursor sends the call again with your answer; **Stop** cancels the question
and the call isn't sent again. A call that keeps asking for more than 10
rounds ends with an error.

Scheduled runs and headless turns (plugins, sub-sessions, wake-ups) have
nobody to ask: they **decline at once**, and the tool result tells
the model what the server wanted, so its reply can say so. Whatever the
outcome, the model sees what was asked and whether you answered, never the
values you entered. A form Precursor can't show (nested fields) or a link that
isn't `https` is declined the same way. Agents mode is not covered: an agent's
runtime connects to its servers itself.

### Approving tool calls

Whether a tool runs on its own follows the conversation's
[tool approval policy](/features/approvals). Under **balanced**, only tools the
server marks read-only (`readOnlyHint`) run without asking. An approval is
Precursor's own check before a call reaches the server; a server may still
[ask its own question](#when-a-server-asks-you-something) during the call.

## As a server — exposing your conversations

The built-in **`precursor`** server exposes Precursor's data to MCP hosts. Every
section but **Canvases** is **off by default**; enable them in **Settings → MCP servers →
Precursor capabilities** (**Select all** / **Unselect all** flip them at once).
Only the tools of exposed sections are advertised.

| Section(s) | Tools / what they give |
| --- | --- |
| Topics, messages, chats, agents, live | Read topics (with their slug `path`), messages (with a `permalink` per message), chats, agent tasks, meetings. |
| Search | Substring search across every exposed surface; each hit names its `accessor` (`get_chat`, `get_agent`, …). |
| [IQ](/features/iq) (`iq`, `iq_ask`) | `retrieve` (ranked, cited passages) and `ask` (a cited answer). Each hit is gated by its source's section. |
| Notes and posting | `append_note` files text into a topic; `post_message` runs a full reply, in the app (it must be running), and answers busy while another turn runs in the topic. Both return the topic's title, path and URL. |
| [Side chats](/features/chats#side-chats) (`side_chats`) | `create_side_chat` from a topic, a reply or a quote. |
| [Step plans](/features/step-by-step) (`step_plans`) | `create_step_plan`, `list_step_plans`, `get_step_plan`, `amend_step_plan`, `edit_step_plan`, `run_step_plan`, `pause_step_plan`. |
| Skills, memory (`memory_write`), schedules, reminders | Read and manage them. |
| [Self wakeups](/features/scheduler#self-wakeups) (`wakeups`) | `schedule_wakeup`, `cancel_wakeup`: pause a topic, chat or agent (named by its id) and wake it up later with a prompt. Precursor's own agents always have them. |
| [Sub-sessions](#sub-sessions) (`sessions`) | `spawn_session`, `send_to_session`, `get_session_status`, `read_session`, `list_sub_sessions`, `cancel_session`: delegate a task to a new chat, topic or agent and get its result back. Opt-in even for Precursor's own agents. |
| [Agent](/features/agents-mode/artifacts-state#durable-state-the-private-scratchpad) and [workflow](/features/workflows/steps#pipeline-state-what-a-workflow-remembers) state | Durable key/value state. |
| [Workspaces](/features/workspaces) / Edit workspaces | `list_workspaces`, `list_workspace_files`, `read_workspace_file`; edit adds `create_workspace` (empty or git clone), `create_workspace_file`, `write_workspace_file`, `create_workspace_folder`. Agents still ask before each write. |
| [Canvases](/features/canvas) (`canvas`, on by default) | `canvas_guide`, `list_canvases`, `read_canvas`, `write_canvas`, `edit_canvas`: visuals shown inline in a reply, kept in the built-in Canvas workspace. Scheduled, wakeup, `post_message`, sub-session and plugin turns keep them, with the workspace file tools. |
| Basic tools | Stateless helpers ([below](#basic-tools)). |

With every section off, only `precursor_info` is advertised. The tool-by-tool
behaviour of step plans and the event relay are in the
[MCP reference](/reference/mcp#the-precursor-server).

### Basic tools

| Tool | What it does |
| --- | --- |
| `get_datetime` | Current date, time, weekday, ISO week and UTC offset, in any IANA `timezone`. |
| `convert_timezone` | Convert an ISO 8601 date-time between zones. |
| `date_math` | Shift a date, or measure a gap (including business days). |
| `calculate` | Arithmetic and common math functions, no arbitrary code. |
| `convert_units` | Length, mass, volume, time, data size, speed, temperature. |
| `generate_uuid` | UUID v4 or v7, up to 100 at a time. |
| `random_value` | Secure URL-safe or hex tokens, integers in a range. |
| `hash_or_encode` | MD5/SHA hashes; base64, URL, hex and HTML encode/decode. |
| `count_text` | Characters, words, lines, sentences, paragraphs, estimated tokens. |
| `get_system_info` | App version, OS, architecture, Python, locale, time zone (no host/user names or paths). |

### Sub-sessions

With the **Sub-sessions** capability on, a model can hand a task to a new chat,
topic or agent, keep working, and get the result back when the child is done,
the way sub-agents work in Claude Code or the Copilot app.

| Tool | What it does |
| --- | --- |
| `spawn_session` | Create a chat, topic or agent (`kind`) with a `prompt` as its first message, link it to its parent and start it. Returns its `conversation_id`, `title`, `url` and `status` at once; `wait=true` waits for the first reply instead. |
| `send_to_session` | Send a message to any chat, topic or agent and start its turn. Answers `busy` while a turn runs there; refused at the running limit when the conversation is not a sub-session. Also takes `wait`. |
| `get_session_status` | `queued`, `running`, `needs_approval`, `blocked`, `failed`, `cancelled` or `idle`, with the newest message id, the parent and the number of children. |
| `read_session` | The user and assistant messages after `since_message_id`, and the `next_cursor`. |
| `list_sub_sessions` | The children of a conversation, with their status. |
| `cancel_session` | Stop a conversation's turn or agent run and, with `cascade` (default), its sub-sessions. Queued children are dropped. |

The child sees nothing of its parent's conversation, so the prompt must be a
complete brief. In a Precursor chat, topic or agent, a sub-session is always
the child of the conversation that spawned it: the app sets
`parent_conversation_id` itself, whatever the model wrote, so a child can't
start a tree of its own or reset its depth. An external MCP host passes the
parent (only a conversation in the middle of a turn) or spawns a root session. A topic
spawned by a topic sits under it in the topic tree. A `wait` is capped by the
scheduled run timeout; when it runs out, the parent is notified instead.

**Hand-back.** When a child comes to rest (its turn ends, or its agent run
stops), its parent gets an automatic turn marked
`↩ Sub-session report`, with the outcome, an excerpt of the reply and the
child's id. Children that finish together report in one turn. A parent that is
busy gets it once it rests, never as a second turn alongside; each report is
delivered once, even across a restart: the report is saved in the parent's
conversation before its turn starts, and a turn the restart cut short runs
again from it if nothing answered it yet. An agent parent's notice is stored
until the agent accepts it; one a restart caught before that is sent again, so
it may arrive twice but is never lost. A child waiting for a tool approval
tells its parent once, with a link: **you** approve in the child, the parent
can't. Once you answer and the child's turn ends, the parent gets its result. `notify_parent=false` (or `notify=false`) turns the report off.

**Limits.** Set in **Settings → System → Sub-sessions**; a refusal names the
limit and its setting.

| Setting | Default | Limits |
| --- | --- | --- |
| `sub_sessions_max_depth` | `2` | How deep the tree goes (1–5). With `2`, a child may spawn its own children, and those may not spawn further. |
| `sub_sessions_max_children` | `5` | Children one conversation may have working at once (1–20). |
| `sub_sessions_max_running` | `3` | Turns the sub-session tools run at once across the app (1–20): children, sends outside a tree and report turns, each conversation counted once. Extra spawns are `queued` and start in order as slots free up. A report turn is never refused, so it can go one past the limit per parent. |
| `sub_sessions_max_tree_turns` | `30` | Turns one tree may start in all (1–500): each spawn and each `send_to_session` counts one, whatever its depth, including a send to the tree's root conversation. Once they are spent, further spawns and sends in the tree are refused. Report turns aren't counted, nor messages you send the root yourself: the budget bounds the delegated work, not every turn the tree causes. |

Every status the tools return (`spawn_session`, `send_to_session`,
`get_session_status`) carries `tree_turns_left`, the turns the tree may still
start, so a model can plan with what is left. A conversation's own turns are
kept on the books when it is deleted. The budget counts
turns, not tokens: a turn can't be stopped halfway through.

**One turn at a time.** A conversation never runs two turns at once: a
message you send while a sub-session turn (or a wakeup, a step-by-step turn, a
scheduled run) is starting there is refused with "A turn is already running",
and your text goes back to the composer; `post_message` answers busy. A queued child the user is talking to waits until that turn ends.

**In the app.** A conversation with children shows a **Sub-sessions** strip
above its composer, one chip per child with its status; ⌘/Ctrl-click opens it
in a background tab. A child shows **Spawned by** with a link to its parent. Reports
appear in the parent as **Sub-session report** messages.

<Screenshot src="/screenshots/sub-sessions.png" alt="A chat with a Sub-sessions strip above its composer: two finished child chats and one running" caption="A parent chat after its sub-sessions reported back: one chip per child with its status, ⌘/Ctrl-click to open it in a background tab." />

::: warning A new write surface, off by default
A model with these tools starts conversations, and those may run tools of
their own under your [approval policy](/features/approvals). The section is
off by default, and unlike most sections it also applies to Precursor's own
agents. Scheduled, wakeup and `post_message` turns never get the tools; a
sub-session keeps them only below the depth limit, and one spawned without a
parent (by an external host) never gets them. The REST routes that create, send,
cancel or return message content are [local only](/reference/api#sub-sessions).
:::

### Transports

- **stdio** — `python -m precursor.backend.services.mcp.precursor_server`, for a
  host that launches it as a subprocess. Writes made this way reach open windows
  only when Precursor itself launched the process; an external host should use
  HTTP.
- **HTTP** — `/mcp` (streamable HTTP), in-process. **Off by default**,
  loopback-only, Host-header allowlist, no auth.

::: warning Keep MCP-over-HTTP local
The HTTP transport has no authentication and only binds to loopback. Leave it
that way unless you front it with your own authenticating proxy.
:::

See the [architecture reference](/reference/architecture#mcp) for the full
picture.

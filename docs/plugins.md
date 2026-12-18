# Plugins

Precursor is intentionally small. Anything that is not part of "topics, chat,
GitHub" should live in a plugin.

A plugin is **one Python package** that can bring three things:

| Contribution | How | Where it shows up |
| --- | --- | --- |
| **Backend** | `registry.add_router(...)` | FastAPI routes under `/api/<plugin>` |
| **UI** | `registry.add_section(...)` + a built ES module in the wheel | A whole section: sidebar rail, home card, ⌘K entry, route at `/<id>` |
| **Settings** | `registry.add_settings_page(...)` | Its own page in the Settings modal, with a namespaced store |
| **Tools** | `registry.add_mcp_server(...)` | The MCP catalogue, with the same toggles as core's built-ins |

Install the package, restart, and all three appear. Uninstall it and they all
go. The **kanban board**
([`precursor-kanban`](https://github.com/lrivallain/precursor-kanban)) is the
reference implementation — read it alongside this document.

## Anatomy

```
my_plugin/
  pyproject.toml               # entry point in the `precursor.plugins` group
  src/my_pkg/
    plugin.py                  # register(registry)
    router.py                  # FastAPI routes
    mcp_server.py              # optional MCP tools (stdio subprocess)
    web/                       # BUILT frontend, served from the wheel
      index.js
  web/src/index.tsx            # frontend source: calls registerSection()
```

## Backend

Import from `precursor.plugin_api` — that module is the surface we keep stable,
unlike `precursor.backend.*`, which is internal and moves freely.

```toml
# pyproject.toml
[project.entry-points."precursor.plugins"]
my_plugin = "my_pkg.plugin:register"
```

```python
# my_pkg/plugin.py
from fastapi import APIRouter
from precursor.plugin_api import PluginRegistry

router = APIRouter(prefix="/api/my-plugin", tags=["my-plugin"])


@router.get("/ping")
async def ping():
    return {"ok": True}


def register(registry: PluginRegistry) -> None:
    registry.add_router(router)
    registry.add_section(id="my-plugin", title="My section")
    registry.add_settings_page(title="My plugin")
    registry.add_mcp_server(name="tools", module="my_pkg.mcp_server")
```

Contributions are attributed automatically — the registry knows which plugin is
registering, so ids and MCP server names are namespaced for you and a stray call
outside `register()` raises rather than landing anonymously.

Discovery runs **once per process**, during `create_app()` — deliberately before
the SPA catch-all, since routes match in registration order. A plugin that
raises is recorded with its error, surfaced in **Settings → Plugins**, and never
crashes the host.

### What `plugin_api` gives you

`get_session` / `SessionLocal`, `get_settings`, the `Topic` model, `GitHubClient`
with its typed errors, the shared issue read models, and the
`require_github_repo` / `require_github_token` guards — so a plugin's GitHub
endpoints return exactly the same errors as core's. `PLUGIN_API_VERSION` is
bumped on any breaking change.

A plugin that talks to the user outside the chat view (a voice assistant, say)
keeps its exchanges in ordinary conversations, so they are listed, searched and
exported like the rest. Its lines, the assistant's turns it delegates and their
approvals can land in any topic or chat (a voice session started from the
conversation the user works in), named by a `ConversationRef` (from
`find_conversation`, `ensure_chat`, `create_chat`...) or, for a chat, by its
id. A `ConversationRef` must still name the same row (its public id), and an
agent's is refused. These act as the user's request through the plugin: only
renaming, archiving and discarding are limited to the plugin's own chats. The
first parameter of `ask_assistant`, of the approval functions and of
`call_tool` is now `conversation`; `chat_id=`, its former name, is still accepted.

- `ensure_chat(session, owner, title=, system_prompt=)` returns the plugin's own
  chat (a `ConversationRef`), created on first use or after a delete or archive,
  its system prompt re-applied each call (it commits the session).
- `append_message(session, conversation, role, content, kind=)` stores a finished
  line in a topic or chat (a blank one is skipped), and
  `recent_messages(session, conversation, limit=)` reads the last ones back
  (each `ChatLine` with its `kind`). `kind="my-plugin.voice"` marks who said a
  line, so the view can name it (see [Message kinds](#message-kinds)).
  `append_chat_message` and `recent_chat_messages` do the same for a chat id.
- `plugin_conversations(session, "my-plugin.", limit=50)` lists the topics and
  chats holding a line under one of the plugin's kinds, the ones it took part
  in, latest activity first (`PluginConversation`: the `ConversationRef`, with
  its title, and `last_activity`, its newest message's time); archived ones are
  left out. The prefix is a kind namespace ending with a dot, so a section can
  list them without keeping a list of its own.
- `recent_conversations` lists the topics and chats the user touched last, and
  `search_content(query)` returns IQ's cited excerpts for a query.
- `start_conversation(session, kind, prompt, title=)` hands a subject over to a
  new topic, chat or agent and runs its first turn, queued when the app's run
  limit is full; a refusal (Agents mode off, an empty prompt) raises
  `PluginConversationError`.
- `find_conversation` and `read_conversation(session, public_id)` look up a
  topic, chat or agent and read its last lines; `send_to_conversation` sends it
  a new turn. A topic or chat busy with a turn or an approval is waited for
  (`wait=`, 120 s); an agent at work or a full run limit raise
  `PluginConversationError`. `search_hits(query)` gives
  IQ's matches as `SearchHit`s (kind, title, excerpt, link) for a plugin's own
  display.
- `ask_assistant(conversation, prompt)` runs one turn of Precursor's assistant
  in a topic or chat, with its history and instructions and the user's MCP
  servers on (WorkIQ, GitHub…), and returns an `AssistantAnswer` (`reply`,
  `awaiting_approval` when a tool waits for the user's approval there). The
  turn and its reply are stored like any other. Of Precursor's own server it
  keeps the workspace file tools and the canvas tools (`canvas_guide`,
  `list_canvases`, `read_canvas`, `write_canvas`, `edit_canvas`), never the
  rest (no `post_message`): asked for a detailed page, it draws a canvas in
  the conversation and the reply embeds it; asked again, it edits that canvas
  in place. Someone is there to answer: a
  call parked in a topic gets no unattended deadline, and the next turn moves
  on from one left parked, as in a chat. A turn already running there is
  waited for (`wait=`, 120 s); the turn itself gets `timeout=` (120 s), past
  which it is stopped and its prompt stays without a reply. A Stop, a timeout
  or a conversation still busy raise `PluginConversationError`. `kind="my-plugin.delegated"` stores the prompt with
  that [message kind](#message-kinds), so a request the plugin wrote doesn't
  show as one the user typed. For a voice plugin, three more options:
  `on_text=` (an async callable) hears the reply's text as the model writes it,
  every round's, to read it out sentence by sentence (the full reply is still
  returned). The text is raw: markdown, canvas fences and the trailing `suggest`
  block the returned reply drops. The listener runs inside the turn, so it must
  return quickly (queue the text, hand work to a task); one that raises is logged
  and told nothing more; `servers=` keeps only
  those of the user's enabled tool servers for the turn (it never enables one),
  so it doesn't wait for servers it won't use; `model_prompt=` is what the model
  reads instead of `prompt` (extra instructions), while the conversation keeps
  `prompt`. `model=` runs this turn only on another model (a fast one for a
  voice turn), leaving the conversation's own: a `ConversationLLMSelection`,
  or a mapping of its fields (`provider` and `model`, or a preset `category`,
  and `reasoning_effort`, `context_tokens` for its history budget, 128 000 when
  left out); one that doesn't validate raises
  `PluginConversationError`. To stop such a turn, cancel the task awaiting it.
- When such a turn stops on an approval, the plugin can carry on without the
  page. `pending_approvals(session, owner, conversation)` lists the calls
  waiting in a topic or chat, oldest first (`PendingApproval`: `id`, `kind`
  `"tool"` or `"intent"`, `tool_name`, `server`, the raw `arguments`,
  `expires_at`, when an unattended (scheduled) run's call is denied unanswered,
  `None` for the calls of `ask_assistant`'s turns, which wait until answered;
  for the model's own `request_approval`, the `action`, `reason` and `risk` it
  gives, to read out; for a tool call, `reason` says why it must wait).
  `decide_approval(session, owner, conversation, approval_id, approve=,
  feedback=)` answers one for this call only, as the approval card does (open
  views update; the plugin named by `owner` is logged), and returns how many
  still wait. `resume_assistant(owner, conversation, on_text=, timeout=,
  servers=, model=)` then runs the rest of the turn headless: the decided calls run,
  the model reads the answers and goes on, and it returns an `AssistantAnswer`
  (`awaiting_approval` again if it stops on another). Like `ask_assistant`,
  `on_text=` hears its text as it is written, `servers=` keeps only some of
  the enabled tool servers (pass the turn's own), `model=` is a model for this
  turn only (pass the turn's own too: a resume otherwise runs on the
  conversation's model), a Stop or `timeout=` (120 s)
  stops it, and so does cancelling the task awaiting it; a sign-in a tool
  needs meanwhile raises the app's banner. A stopped, timed-out or failed turn
  raises `PluginConversationError` with the reason. `resume_assistant`
  refuses while a call still waits, another turn runs there
  or nothing is left to resume (`PluginConversationError`).
- `create_chat(session, owner, title=, system_prompt=)` starts a new chat on the
  plugin's own list (one per voice session, say); `owned_chats(session, owner)`
  lists the ones still in the app, last used (newest message) first
  (`OwnedChat`: the chat, created and last-used times); `rename_chat`,
  `archive_chat` and `discard_chat` (deletes it, with its canvases, only if
  nothing was said in it and no turn is running) act on them and refuse a chat
  the plugin doesn't own.
- `tool_servers(session)` describes the user's enabled tool servers
  (`ToolServer`: name and `ToolInfo` name, first line of description,
  `read_only` and `input_schema`), so a plugin's own model knows when to hand a
  request to `ask_assistant`, or which read-only tool to run with `call_tool`. Only the
  tools such a turn can call are listed (of Precursor's own server, the
  workspace file and canvas tools).
- `call_tool(session, conversation, server, tool, arguments, timeout=)` runs
  one read-only tool of an enabled server and returns its text, with no model
  involved: the agenda read in about two seconds with WorkIQ's `fetch` instead
  of a turn asking Copilot. `conversation` is the topic or chat the read is
  made for (a `ConversationRef`, such as the one a voice session is held in),
  or a chat by its id (`chat_id=` is still accepted): its approval policy and
  its allow and ask rules decide, as for a tool call of its own turn, so a
  topic that allows the tool lends that permission, and a read named for a
  stricter topic follows its rules, not those of the plugin's own chat. Refused with `PluginConversationError`: a server that isn't
  enabled (or Precursor's own), a tool that may change data, a call those
  rules would hold, an unknown conversation (or an agent), an unreachable server, an error
  result or no result in time.
- `generate_text(session, system=, prompt=, usage_source=)` runs one tool-less
  completion with the app's chat model (`LLMCallFailed` on error).
  `write_html_canvas(session, conversation_public_id, name, html)` stores an
  HTML canvas of a topic or chat and returns a `CanvasRef` (its ```canvas
  `embed` block and the `/raw` `url` to frame it). It may commit `session`, and
  raises `CanvasError` for an unknown conversation or a canvas the user moved
  to another workspace; `canvas_guide()` is the
  guide the app gives its own model for writing one (theme variables, SDK).
- References beyond conversations: `find_reference(session, value)` takes
  back whatever the app gave (an in-app link, a topic's, chat's, agent's or
  message's public id, a live session's slug, a ```canvas block) and returns a
  `Reference` shaped like `ConversationRef` (`kind` is also `live`, `canvas` or
  `message`; `conversation` is the topic or chat a message or canvas belongs
  to). `message_reference` links one message (the link scrolls to it).
- Canvases: `conversation_canvases(session, public_id)` lists a topic's or
  chat's canvases (moved ones included), `find_canvases(query)` searches them
  through IQ, `get_canvas(session, fence)` resolves a ```canvas block to where
  the file is now, and `read_canvas_text` gives the words it shows. Each
  `CanvasEntry` has its `fence`, `embed` block, `url` (the canvas beside its
  conversation) and `raw_url` (for an iframe).
  `embed_canvas(session, public_id, canvas, text=)` shows an existing canvas in
  another topic or chat as an assistant message with its fence: the file is not
  copied, and the fence follows it if it moves.
- `read_live_session(session, id_or_slug, transcript_lines=)` returns a live
  session's `LiveSessionDigest`: its `Reference`, dates, summary, notes,
  insights and its last transcript lines (with speaker names).
- `resolve_speech_service_auth(session)` gives the host and headers (the key as
  `api-key` and `Ocp-Apim-Subscription-Key`, or an Entra bearer from the Azure
  CLI sign-in) to call the Azure Speech resource set in Settings from the
  backend, and its language. Fetch them per connection (the bearer lasts about
  an hour) and never pass them to the browser or a log. It raises
  `SpeechAuthError` when no credential can be had.

## MCP tools

```python
registry.add_mcp_server(name="board", title="Kanban boards", module="my_pkg.mcp_server")
```

The server is launched as `<running interpreter> -m my_pkg.mcp_server` with the
app's environment forwarded, so it reaches the same database, settings and
credentials as the UI — exactly how core's own in-tree servers work. Write it
with the MCP SDK's `MCPServer` and expose `main()`:

```python
from mcp.server.mcpserver import MCPServer

mcp = MCPServer("my-plugin")


@mcp.tool()
async def list_things() -> list[dict]:
    """Docstrings are the tool description the model reads."""
    ...


def main() -> None:
    mcp.run()
```

> **Target MCP 2.** The server runs in Precursor's own environment, so it gets
> whichever MCP SDK Precursor requires: `mcp>=2.2,<3`. MCP 2 renamed `FastMCP`
> to `MCPServer` (`mcp.server.fastmcp` no longer imports), so a plugin written
> for MCP 1 fails at startup. Declare `mcp>=2.2,<3` yourself so the resolver
> can't pair your plugin with an SDK it wasn't written for; see the
> [MCP v2 migration guide](https://py.sdk.modelcontextprotocol.io/v2/migration/).

It is registered as `<plugin_id>.<name>`, appears in **Settings → MCP servers**
attributed to the plugin, and inherits the per-surface enable toggles. Use
`url=` instead for a hosted `streamable_http` server.

Keep that namespaced server ID and your MCP tool names unchanged. Core generates
stable, provider-safe aliases when advertising tools to the model, then routes
calls back to the original server/tool pair. Plugins do not need to remove dots
from server IDs or implement their own model-specific naming.

## Frontend

A plugin's UI is a **separate bundle**, shipped inside the wheel and imported by
the SPA at runtime from `/api/plugins/<id>/assets/index.js`. Nothing has to be
built into core.

The entry URL in each descriptor carries the file's modification time
(`index.js?v=…`), and every bundle file is served with `Cache-Control: no-cache`
and an `ETag`: a browser revalidates each load, gets a `304` while the file is
unchanged, and picks up a new build of the plugin on a normal reload.

### Sections

```tsx
// web/src/index.tsx
import { SquareKanban } from "lucide-react";
import { registerSection } from "@precursor/host";

registerSection({
  id: "my-plugin",              // must match the backend descriptor's id
  label: "My section",
  icon: SquareKanban,
  description: "Shown on the home card.",
  openLabel: "Open it",
  colors: { /* Tailwind class tokens */ },
  accent: { light: "#0891b2", dark: "#22d3ee" },
  Provider: ({ host, children }) => <MyProvider host={host}>{children}</MyProvider>,
  Sidebar: MySidebar,
  Main: MyMain,
  Title: MyTitle,
});
```

The `id` is also the section's top-level URL segment, so keep it URL-safe. The
section owns everything under that route: core hands it the remaining segments
and the hash and stays out of the way.

A registered section always appears. Sections could once gate themselves on app
state and hide until it was satisfied, which made an installed, enabled plugin
silently absent — indistinguishable from a broken one. If your section needs
setup (kanban wants a configured GitHub repository), say so from `Main`, where
the user actually lands, rather than removing the section from the sidebar.

`Provider` wraps the app shell while the section is active, which is where shared
state goes: `Sidebar` and `Main` render into different subtrees.

`onNew` puts a "New …" button in the sidebar header, labelled by `newLabel` and
tinted with the section's own palette — core owns the button so every section's
sits in the same place, the section owns what it does. Omit `onNew` and there is
no button; a label with nothing behind it is worse than none. The kanban board
uses it to open its own settings, since "new" there means "track another
project":

```tsx
newLabel: "Add a project",
onNew: (host) => host.openSettings("kanban"),
```

### Settings pages

A plugin with configuration declares a page and gets its own entry in the
Settings modal, under a **Plugins** group:

```python
registry.add_settings_page(title="My plugin")  # id defaults to the plugin's
```

```tsx
import { registerSettingsPage, usePluginSettings } from "@precursor/host";

function MyPanel() {
  const { value, setValue, save, saving, dirty, sharedSave } = usePluginSettings("my-plugin", {
    some_option: "",
  });
  if (value === null) return null;
  return (
    <>
      {/* … your form … */}
      {!sharedSave && <button disabled={!dirty || saving} onClick={() => void save()}>Save</button>}
    </>
  );
}

registerSettingsPage({ id: "my-plugin", label: "My plugin", icon: Cog, Component: MyPanel });
```

In the Settings panel, a page built on `usePluginSettings` joins the panel's
form: the footer's **Save** writes its draft along with core's settings,
closing the panel with the draft pending asks first, and a failed save shows in
the footer, named after the page's label. The draft also survives switching to
another tab and back, as a core tab's does, until the panel closes. If the
load fails, the page gets the defaults with `error` set and `dirty` false (so
the footer's Save doesn't write the defaults over the stored settings), and it
loads again the next time the tab opens, as long as nothing was edited.
`sharedSave` is `true` there, so the page can leave out its own Save button;
`save()` still works for a page that keeps one. Outside the panel (a page
rendered elsewhere, or an older host without the field), `sharedSave` is
`false` or missing and the page saves on its own as before. A settings page
that doesn't use the hook is unchanged: it owns its saving.

A settings page that throws while rendering doesn't take the Settings panel
down. The page is replaced by a short message (the page failed to load, see the
browser console, with a link to the **Plugins** tab to turn the plugin off),
and the error is logged as `plugin settings page "<id>"`. The unsaved drafts
of every plugin id the page passed to `usePluginSettings` are dropped, so they
neither keep the panel dirty nor get saved unseen (a draft another page shares
goes too). Leaving the tab and coming back tries the page
again, and so does registering a new component under the same id (a fixed
build).

Values are stored as **one opaque JSON object per plugin**, at
`/api/plugins/installed/<id>/settings` (and `plugin.<id>` in the settings table).
Core never looks inside it, which is the point: a plugin can add, rename and drop
its own keys without touching core's settings schema, and two plugins can't
collide. `PUT` replaces the whole document, so a plugin can remove a key it no
longer uses.

The plugin's **backend** reads the same blob:

```python
from precursor.plugin_api import get_plugin_settings, read_plugin_settings, write_plugin_settings

values = await get_plugin_settings("my-plugin")  # opens its own session
values = await read_plugin_settings(session, "my-plugin")  # inside a request
await write_plugin_settings(session, "my-plugin", {**values, "x": 1})  # replaces it, commits
```

`get_plugin_settings` works from anywhere — including the plugin's MCP
subprocess — so a tool server can read what the panel wrote.
`write_plugin_settings` lets the backend change them itself (a voice command
that adds an entry, say); it replaces the whole document, so start from what
you read.
> **Don't put secrets in there.** Unlike core's own settings, a plugin's blob is
> returned to the client verbatim — there is no redaction, because core has no
> schema telling it which key is a credential. A plugin needing a token should
> keep it out of this store.

### Renaming a section or settings page at runtime

A section's labels and a settings page's label are read from the registry, so
a plugin whose name is a user setting can change them after loading:

```ts
import * as host from "@precursor/host";

function applyName(name: string) {
  host.updateSection?.("my-plugin", {
    label: name,
    description: `Talk to ${name}.`,
    openLabel: `Open ${name}`,
    keywords: name.toLowerCase(),
    newLabel: `New ${name} session`,
  });
  host.updateSettingsPage?.("my-plugin", { label: name });
}
```

`updateSection(id, patch)` changes `label`, `description`, `openLabel`,
`keywords` and `newLabel`; a field left out (or `undefined`) keeps its value.
`updateSettingsPage(id, { label })` renames the settings tab. The sidebar rail
and switcher, the home card, the command palette, the tab bar, the window title
and the Settings tab list follow at once, in every mounted tab, with no reload
(a tab past `tabs_max_mounted` catches up when it is opened);
the section's own components stay mounted. Calling `registerSection` again with
the same id has the same effect (and also replaces its components and accent).
An update for an id nothing registered does nothing but log a warning.

Both are newer than `HOST_API_VERSION` 2, so reach them through
`import * as host` and call them as `host.updateSection?.(…)`: on an older host
the section keeps its registered labels.

### Overlays

A plugin can keep a small surface on screen whatever the user looks at (a
floating mini player while a voice session runs, a status chip):

```tsx
import * as host from "@precursor/host";

host.registerOverlay?.({ id: "my-plugin", Component: MiniPlayer });
```

`id` is the plugin's section id: the overlay shows only while that section is
enabled. It is mounted once per window, so it survives navigation and tab
switches, and gets `host.activeSection` (the section on screen in the focused
tab), `host.openSection(id)` and `host.openTopic(id)`, `openChat(id)` and
`openAgent(id)`. These open a conversation in the focused tab, which switches
section, without a reload (or bring up the tab already showing it); they are
newer than `openSection`, so call them as `host.openTopic?.(id)`. Keep state that must outlive the section in a
module-level store, not in the section's components, which unmount when the
user leaves it. Newer than `HOST_API_VERSION` 2: import the module as a
namespace, as above, and call it only if present. A named import of a missing
export fails when the module loads, which drops the whole plugin on an older
host. An overlay that throws is hidden (and logged); the rest of the app stays.

### Quick actions

A plugin can add a tile to the floating quick actions, the dock of "New …"
tiles at the bottom right:

```tsx
import * as host from "@precursor/host";

const unregister = host.registerQuickAction?.({
  id: "my-plugin",
  label: "New voice session",
  icon: Orb, // any component taking { size?, className? }
  colors: ["#fbbf24", "#d97706"], // optional: the glyph's [dark, light] shades
  run: (h) => {
    h.openSection("my-plugin");
    startSession(); // the plugin's own store
  },
});
```

`id` is the plugin's section id: the tile shows only while that section is
enabled. Plugins' tiles sit at the far end of the dock, in their sections'
order, with the same magnification, label and keyboard access as core's.
Without `colors` the glyph takes the app accent. `run` gets the same host as an
overlay (`activeSection`, `openSection(id)`, `openTopic?.(id)`, `openChat?.(id)`,
`openAgent?.(id)`) on a click or keyboard activation;
a throw or a rejected promise is logged and the dock stays. The call returns a
function that removes the tile. Newer than `HOST_API_VERSION` 2: call it
through the namespace, as above.

### Keyboard shortcuts

A plugin can add an app-wide keyboard shortcut. It is listed in the shortcut
help (**?**) in a group named after the plugin:

```tsx
import * as host from "@precursor/host";

const offStart = host.registerShortcut?.({
  id: "my-plugin.voice", // <plugin id>.<name>
  keys: ["Mod", "Shift", "J"], // key caps for the help; Mod is ⌘ or Ctrl
  description: "Start a voice session here, or mute the mic",
  matches: host.modKey("j", true), // ⌘/Ctrl + Shift + J
  run: (h) => startOrMute(h.activeSection),
});

// A bare key takes that key from the whole app (Space scrolls a page, for
// one), so register it only while it means something, here during a session.
function onSessionStart() {
  const offTalk = host.registerShortcut?.({
    id: "my-plugin.talk",
    keys: ["Space"],
    description: "Interrupt the assistant",
    matches: host.bareKey(" "),
    scope: "not-typing",
    run: () => interrupt(),
  });
  onSessionEnd(() => offTalk?.());
}
```

- **`id`** is `<plugin id>.<name>`. When the plugin has a section, the part
  before the first dot is its id (so a section id with a dot won't match): the
  help group takes the section's label, and the shortcut works only while the
  section is enabled. Without a section, the group is titled with that part as
  it is.
- **`matches(e)`** tests a `KeyboardEvent`. `modKey(key, shift?)` (⌘ or Ctrl,
  either, on every platform) and `bareKey(key)` (no ⌘, Ctrl or Alt) build the
  matchers core's own shortcuts use. On a Mac, `modKey` takes ⌃ too, which a
  text field uses for its own keys (⌃A, ⌃E), and ⌥ types characters: pick a
  chord with Shift.
- **`scope`**: `"anywhere"` (the default) is for a chord with ⌘/Ctrl or Alt,
  which fires while typing too. `"not-typing"` is for a bare key, skipped while
  the focus is in a text field. A bare key given `"anywhere"` is treated as
  `"not-typing"`, so a shortcut never swallows a letter the user types. A bare
  Space or Enter is also left to a focused button, link or row.
- **`run(host, e)`** gets the same host as an overlay (`activeSection`,
  `openSection(id)`, `openTopic?.(id)`, `openChat?.(id)`, `openAgent?.(id)`)
  and the key press (to wait for its `keyup`, for a push to talk). It runs in
  the focused tab only, never while a dialog is open, and not again on a held
  key's repeats. A throw or a rejected promise is logged.
- **Core always wins.** A key core owns is never a plugin's: one of core's
  shortcuts with a key of its own (**⌘K**, **?**, **⌘B**…), **Escape**, and,
  installed as an app, its tab keys (**⌘T**, **⌘W**, **⌘1…9**, **⌃Tab**). The
  plugin's shortcut is skipped, with a console warning the first time. The
  **t** sequences and a key a component already handled never reach a plugin
  at all. When two plugins' shortcuts match the same key, the one registered
  first keeps it; the other is skipped and warned about once. Collisions are
  found on the key press itself, since `matches` is code, so the help still
  lists a shortcut that collides: check the console.

The call returns a function that removes the shortcut (and its line in the
help). Newer than `HOST_API_VERSION` 2: call it through the namespace, as
above, and read `host.modKey` and `host.bareKey` the same way.

### Message kinds

Lines a plugin stores with `append_message(..., kind=...)` would otherwise
read like the assistant's own turns, and a prompt it hands over with
`ask_assistant(..., kind=...)` like one the user typed. A kind tells them
apart: the backend stores it on the message (`Message.kind`) and returns it in
the topic's or chat's messages, and the frontend names its sender with the
label and icon the plugin registered, in a topic as in a chat:

```tsx
import * as host from "@precursor/host";
import { Orb } from "./Orb"; // any component taking { size?, className? }

// One kind per speaker: the label shows on user and assistant rows alike.
host.registerMessageKind?.("my-plugin.voice", { label: "My assistant", icon: Orb });
host.registerMessageKind?.("my-plugin.heard", { label: "You, spoken" });
```

`registerMessageKind` is newer than `HOST_API_VERSION` 2: call it through the
namespace as above, since a named import of an export an older host lacks
stops the whole bundle from loading.

- A kind is **namespaced**, `<plugin>.<name>`: lowercase letters, digits, `-`
  and `_`, at most 32 characters. Core's own kinds (`compaction`, `wakeup`, …)
  never hold a dot, so the two can't collide; anything else raises
  `PluginConversationError` (and is ignored, with a console warning, by
  `registerMessageKind`).
- The model still reads such a row **by its role** (`user` or `assistant`), IQ
  indexes it like any other, and a `user` row opens a turn in the timeline and
  can be rewound like a typed prompt.
- The label shows on user and assistant rows alike. In a chat holding a
  plugin's rows (among those loaded), the assistant's own turns are named
  **Precursor**, so both speakers are.
- A kind with no registration (the plugin's frontend isn't loaded) falls back to
  its role's label. Core names its step-by-step automation prompts the same way.

Every bubble also shows its author: an icon in its top corner (the user's
avatar, or the Precursor logo in the instance's colour) and a 3 px coloured edge
on that side (the accent colour, or the instance's). Prompts core writes itself
(`wakeup`, `sub_session`, `step_automation`) get neither. A kind can draw its own:

```tsx
host.registerMessageKind?.("my-plugin.heard", { label: "You, spoken", avatar: "user", badge: Mic });
host.registerMessageKind?.("my-plugin.voice", { label: "My assistant", icon: Orb, avatar: Orb, tone: "#7c3aed" });
host.registerMessageKind?.("my-plugin.delegated", {
  label: "My assistant",
  avatar: Orb,
  tone: "#7c3aed",
  badge: PrecursorMark,
  replyBadge: Orb, // on the assistant's answer to it
});
```

| Field | Effect |
| --- | --- |
| `avatar` | The icon in the corner (drawn at 20 px): the kind's own component, or `"user"` / `"assistant"` for core's icon **and colour** for that author. Defaults to `icon`, else the row's role. |
| `tone` | The edge's colour when `avatar` is the kind's own: any CSS colour. Missing or not a colour, the row's role's colour. |
| `badge` | A small badge at the icon's bottom right (drawn at 10 px): the channel the row came through. |
| `replyBadge` | The same badge on the assistant's plain replies to a row of this kind: the turn the row opens, up to the next prompt, and the reply being written. |

The components take `{ size?, className? }` like `icon`; one that throws is
hidden and logged. These fields are newer than `HOST_API_VERSION` 2: an older
host ignores them and shows the label only.

### `SectionHost`

Every section component receives a `host` — the only thing core promises it:

| Field | Purpose |
| --- | --- |
| `segments` | Path segments after the section root. |
| `hash` | Current URL hash, without the `#`. |
| `navigate(segments, hash?, { push })` | Rewrite the section-relative URL (idempotent). |
| `openTopic(id)` | Leave the section and open a topic. |
| `openSettings(pageId?)` | Open the Settings modal, on a plugin's own page when named. |
| `setPageTitle(title)` | Name the open item in the browser tab (`<title> · <label> · Precursor`); `null` falls back to the label. Newer than `HOST_API_VERSION` 2, so call it as `host.setPageTitle?.(…)`. |
| `openChat(chatId)`, `openAgent(agentId)` | Leave the section and open a chat or an agent. Newer than `HOST_API_VERSION` 2, so call them as `host.openChat?.(…)`. |
| `settings` | App settings, or `null` while they load. |

### `@precursor/host`

The single module a plugin imports from. It re-exports the host's **own** React,
`react/jsx-runtime`, `react-dom` portals, the plugin registry, the HTTP client
(`api`, `request`, `apiErrorMessage`) and shared chrome (`Modal`, `Markdown`,
`EmptyHero`, `IssueLabelChip`, `ContextMenu`, `useConfirm`, `Select`, …).
`HOST_API_VERSION` is this contract's version (currently **2**); the backend's
`PLUGIN_API_VERSION` is the parallel number for the Python contract and moves
independently.

This matters for one hard reason: **there must be exactly one React on the
page.** A plugin bundling its own would give the app two dispatchers and every
hook the plugin called would throw. So plugin bundles mark these specifiers
*external*, and an import map injected into `index.html` points all of them at
the host's `host-runtime.js`.

### Conversations in a section

A section that holds a conversation (a voice session kept as a chat, say)
renders the chat with the app's own view instead of a transcript of its own, and
joins its composer for what the transcript doesn't keep.

`ChatView` and `registerComposerPlugin` are newer than `HOST_API_VERSION` 2:
import the module as a namespace, as in the examples below (named `precursor`
there so it doesn't shadow the section's `host` prop), and use them only if
present. A named import of a missing export fails when the module loads,
which drops the whole plugin on an older host.

**`ChatView`** shows a chat by its public id exactly as the Chats section does:
messages, streaming, tool calls, approvals, canvases, permalinks and the
composer. It is loaded, kept current from the event bus (messages written by
the plugin's backend appear as they land) and marked read while on screen. It
reads and writes no route, so the section keeps its URL, and the draft is the
chat's own, shared with any other view of the same chat. Give it a flex parent
with a height (`flex flex-col min-h-0`).

```tsx
import * as precursor from "@precursor/host";

const { ChatView } = precursor; // at module scope

// in the section's component:
<div className="flex min-h-0 flex-1 flex-col">
  {ChatView ? (
    <ChatView publicId={session.public_id} onArchived={() => host.navigate([])} />
  ) : (
    <MyOwnTranscript />
  )}
</div>
```

| Prop | Purpose |
| --- | --- |
| `publicId` | The chat's `public_id`. |
| `stats` | Show the usage rail beside the transcript (when the user's setting has it on). Off by default. |
| `onArchived()` | The chat was archived from its composer (`/archive`). |

**`registerComposerPlugin`** joins the composer of every topic and chat, in the
Chats section, Topics and any `ChatView`. Call it once at module scope; it
returns a function that unregisters.

```tsx
import * as precursor from "@precursor/host";
import type { ComposerStripProps } from "@precursor/host";

function VoiceStrip({ conversation }: ComposerStripProps) {
  const live = useVoiceSession();
  if (conversation.publicId !== live?.publicId) return null;
  return <div className="rounded border border-border px-3 py-1 text-xs">{live.heard}</div>;
}

precursor.registerComposerPlugin?.({
  id: "jarvis",
  Strip: VoiceStrip,
  onSend: (text, { publicId }) => {
    if (!voice.isLive(publicId)) return false; // not ours: the normal send runs
    voice.say(text);
    return true;
  },
});
```

| Field | Purpose |
| --- | --- |
| `id` | Unique; registering the same id again replaces the entry. |
| `Strip` | Rendered right above the composer with `{ conversation, host }`, for live, non-persisted state. `conversation` is `kind`, `id`, `publicId`; `host` is an overlay's host, so a strip can open a topic, chat or agent it lists (`host?.openChat?.(id)`: an older host passes none); `conversation` keeps its identity while the conversation does. Return `null` for the conversations it has nothing for. Re-render it from your own store: the host only re-renders it with the composer or on navigation. A strip that throws renders nothing. |
| `onSend(text, conversation)` | Offered the typed text (trimmed) before the normal send; may be async. Return `true` when the plugin took it: the composer clears and no assistant turn starts. Return `false` and the normal send runs. Plugins are asked in registration order, the first `true` wins, and a handler that throws counts as `false`. |
| `actions` | Icon buttons in the composer's toolbar, next to the microphone, in every topic and chat (below). |

`onSend` is never offered a slash command (those run in the app) or a message
with attachments (only an assistant turn reads files): both take the normal
send. The text lands behind a pending rewind's cut, like a prompt. While a
handler runs, a second send of the same draft is ignored and what the user types
meanwhile stays in the composer; if they edited the draft and the plugin
declines, nothing is sent (the next send uses the new text). Dictation stops
when the text is offered. The plugin persists what it took, if it wants it in
the transcript.

**Actions** add a button to the toolbar of every topic's and chat's composer,
in a pane, a tab or a `ChatView`: a voice session about the conversation, say.

```tsx
import { AudioLines } from "lucide-react";

precursor.registerComposerPlugin?.({
  id: "jarvis",
  actions: [
    {
      id: "talk",
      label: "Talk about this with Jarvis",
      icon: AudioLines,
      run: (conversation) => voice.start({ about: conversation }),
      visible: ({ kind }) => kind === "chat", // chats only
    },
  ],
});
```

| Field | Purpose |
| --- | --- |
| `id` | Unique within the plugin. |
| `label` | The button's tooltip and accessible name. |
| `icon` | A component taking `size` and `className` (a `lucide-react` icon fits). |
| `run(conversation, host)` | Called on click or keyboard activation with the composer's conversation (`kind`, `id`, `publicId`) and an overlay's host (`host?.openTopic?.(id)` and the rest; an older host passes none); may be async. That button ignores clicks until a returned promise settles (each copy of the composer on its own: guard in `run` if it must never run twice). A throw or a rejection is logged and goes no further. |
| `visible(conversation)` | Optional; return `false` to hide the button for that conversation. Checked when the composer renders and whenever a composer plugin registers, so it suits facts that hold for the conversation; to show or hide on your own state, pass the same entry object to `registerComposerPlugin` again when that state changes: it re-checks every composer, and keeping the object keeps the buttons (and a `run` in progress) and the first unregister function working. A throw hides it. |

Buttons follow plugin registration order, then the order of `actions`. A
button whose icon throws is hidden, a malformed entry is skipped (both logged),
and unregistering the plugin removes its buttons. On a narrow toolbar (a
phone, a side pane) they keep their icon and take less padding. `actions` is
newer than `registerComposerPlugin`; an older host ignores it.

### Message actions

A plugin can add an icon button to the action bar under a message (the row
with the link, copy and edit buttons), in every topic and chat, in a pane, a
tab or a `ChatView`: read a reply aloud, say.

```tsx
import { Volume2 } from "lucide-react";
import * as host from "@precursor/host";
import type { MessageAction } from "@precursor/host";

const readAloud: MessageAction = {
  id: "jarvis.read-aloud",
  label: "Read aloud",
  icon: Volume2,
  run: (message) => player.toggle(message.publicId, message.content),
  visible: (message) => message.role === "assistant" && message.content.trim() !== "",
  active: (message) => player.playing === message.publicId,
};
const unregister = host.registerMessageAction?.(readAloud);
// Registering it again re-checks `visible` and `active` on every message.
const unsubscribe = player.subscribe(() => host.registerMessageAction?.(readAloud));
// To remove it (hot reload): unsubscribe(); unregister?.();
```

| Field | Purpose |
| --- | --- |
| `id` | Unique across plugins (prefix it with the plugin's name); registering the same id again replaces the entry in its place. |
| `label` | The button's tooltip and accessible name. |
| `icon` | A component taking `size` (a `lucide-react` icon fits). |
| `run(message, host)` | Called on click or keyboard activation with the message and an overlay's host (`openTopic?.(id)` and the rest); may be async. That button ignores clicks until a returned promise settles, so for something that lasts (playing audio), start it and return: a second click then reaches `run` to stop it. A throw or a rejection is logged and goes no further. |
| `visible(message)` | Optional; which messages show the button. Without it, assistant replies only. Checked when the message renders and whenever a message action registers: to re-check on your own state, register the action again. A throw hides it. |
| `active(message)` | Optional; `true` while the plugin is at work on that message (reading it aloud): the button is drawn pressed (accent colour, `aria-pressed`). Checked like `visible`; a throw reads as `false`. |

`message` is `id`, `publicId`, `role` (`user`, `assistant`), `kind`
(a plugin's message kind, or `null`), `content` (the raw markdown as stored,
the user's version of an edited reply) and `conversation` (`kind` `topic`
or `chat`, `id`, `publicId`). Key your own state on `publicId`: the same
message in two panes comes as two objects. The buttons sit after the copy
buttons, in registration order, on messages the app has stored (not on a reply
still streaming, a notice or a tool call). A button whose icon throws is hidden and a malformed entry is
skipped (both logged). The call returns a function that removes the button.
Newer than `HOST_API_VERSION` 2: call it through the namespace, as above.

### Building a plugin frontend

Mark the externals, emit one ES module named `index.js`, and write it into
`<import package>/web/`:

```ts
build: {
  outDir: "../src/my_pkg/web",
  lib: { entry: "src/index.tsx", formats: ["es"], fileName: () => "index.js" },
  rollupOptions: {
    external: [
      "react",
      "react-dom",
      "react/jsx-runtime",
      "react/jsx-dev-runtime",
      "@precursor/host",
    ],
  },
}
```

Match the host's React **major**; the instance you get at runtime is the host's.
> **A plugin's frontend is a build product.** `<package>/web/` is generated, not
> committed — your build writes it into the Python package so it ships in the
> wheel. Without it the backend still advertises the section, the SPA has
> nothing to import, and the section silently doesn't appear — Settings ->
> Plugins says so when it detects that state.


#### Two things a host repository would have done for you

Nothing is installed for `@precursor/host`, and nothing scans your sources for
Tailwind classes. Both failures are silent.

**Declare `@precursor/host` yourself.** Nothing is ever installed for that
specifier — the import map supplies it at runtime — so TypeScript has nothing to
resolve. Write an ambient declaration for the members you import:

```ts
// types/precursor-host.d.ts
declare module "@precursor/host" {
  import type { ComponentType, ReactNode } from "react";
  export const HOST_API_VERSION: number;
  export function registerSection(section: SectionPlugin): void;
  export function request<T>(path: string, init?: RequestInit): Promise<T>;
  // …only what you actually import: a narrow shim is one you can keep true.
}
```

The Python side needs no equivalent: `precursor` ships a `py.typed` marker, so
`precursor.plugin_api` type-checks against the installed wheel.

**Ship your own Tailwind utilities.** Tailwind scans the sources it is pointed
at, and yours ship compiled — so nothing generates your classes and the result
is a plugin that renders correct markup with no styling, only in a real install.
Build the utilities into your bundle and inject them, mapping the theme tokens
onto the host's variables so your UI still follows the app's theme and dark
mode:

```css
/* styles.css — no preflight: the host has already applied its own. */
@layer theme, base, components, utilities;
@import "tailwindcss/theme.css" layer(theme);
@import "tailwindcss/utilities.css" layer(utilities);
@source "./src";
@custom-variant dark (&:where(.dark, .dark *));
@theme {
  --color-bg: var(--bg);
  --color-surface: var(--surface);
  --color-border: var(--border);
  --color-text: var(--text);
  --color-muted: var(--muted);
  --color-accent: var(--accent);
}
```

```ts
// Injected once, at module scope, before the section registers.
import css from "./styles.css?inline";
const style = document.createElement("style");
style.textContent = css;
document.head.prepend(style);   // prepend: the host still wins on collisions
```

[`precursor-kanban`](https://github.com/lrivallain/precursor-kanban) is the
worked example of both.

### Bundling into core instead

`frontend/src/plugins/index.ts` still exists for a plugin that lives in this
repository and has no separate release cadence: drop a folder there whose entry
calls `registerSection` at module scope and import it. Whether it renders is
still the backend's call.

## Installing, enabling, removing

**Settings → Plugins** lists everything installed, what each contributes, and
its load error if it has one. From there you can install a package, toggle a
plugin, uninstall it, and restart.

Disabling is total, not cosmetic: the descriptors disappear (so the UI goes), the
routes answer 404, and the MCP servers leave the catalogue. It applies live — the
sidebar, home launcher and command palette update while the panel stays open.

Installing does need a restart, and the app offers a button for it. That is not
laziness: entry points are resolved once at startup and routers are mounted while
the app is built, so importing a new distribution into the live interpreter would
leave a half-installed plugin. Precursor runs the installer out-of-process, then
re-execs itself.

The install command is environment-specific — a `uv tool install` lives in an
isolated environment that `pip install` silently fails to extend — so the backend
detects which installer owns the instance and reports the one that works.

### How an install persists

A `uv tool` environment is **rebuilt from the requirements it was requested
with**, which uv records in `uv-receipt.toml` beside the environment. That file
is the whole of a plugin's persistence, because anything not named in it is gone
after the next reinstall — silently. So Precursor reads the receipt before it
rebuilds anything and restates what it finds: the host's extras and its pinned
wheel, plus every distribution installed alongside them.

That is why a plugin shipping from its own repository needs **no entry in core's
metadata**. Core's `kanban` extra is a convenience for naming the board in a
fresh `pip install`; it is not the mechanism that keeps it installed, and no
plugin needs an equivalent.

Two consequences worth knowing:

- **`precursor service update` carries your plugins across.** It re-states every
  sibling from the receipt, so an update no longer uninstalls them. Where a
  release publishes a wheel built from the same commit as the host, that pin wins
  over the plain name — a nightly gets a same-commit plugin rather than whatever
  PyPI serves.
- **A plugin your index can't serve won't strand the host.** The update retries
  without the optional pieces, and the summary names what it gave up rather than
  reporting success.
- **A nightly host moves to the current nightly.** The `nightly` release is
  replaced as main passes CI, deleting the wheel a nightly install was
  pinned to, so restating that pin would fail with a 404. Adding or removing a
  plugin therefore re-points it at the wheel the release publishes now — the
  only build of that channel still downloadable — and the Settings panel says
  Precursor itself was updated too.

Adding or removing one plugin never narrows the rest: both commands rebuild the
environment from the full receipt. Upgrading one moves **only that plugin** —
the command adds `--upgrade-package <plugin>` and restates everything else as it
is — so a plugin's cadence is its own, never tied to a core release.

Outside `uv tool`, the installer (`uv pip` or `pip`) resolves only what it is
asked for and will move anything else to make it fit. So Precursor passes its own
requirements as a **constraints file**: a plugin release built for an older MCP
SDK fails to resolve instead of downgrading core's `mcp`. Core's extras are left
out of it on purpose — an extra that names a plugin must not decide which release
of it you may pick. Removal is refused only for a distribution
that was *not* installed alongside the tool, since that one arrived as a
dependency of Precursor or of an extra, and dropping it would break the install
— disable the plugin instead.

### Why installing is opt-in

Installing a package runs its build and import code with the privileges of
whoever runs Precursor, and Precursor has no authentication of its own. So the
*mutating* endpoints (install, uninstall, restart) sit behind three gates:

1. the app must be **bound to loopback**;
2. the request must **address** that loopback bind — the `Host` header is
   checked, and a cross-site `Origin` is rejected. A bind address alone is not a
   boundary: a page on an attacker's domain that DNS-rebinds to `127.0.0.1` is
   same-origin to the browser, so no CORS preflight ever runs;
3. the user must switch **Settings → Plugins → "Let Precursor install packages
   for me"** on. It is off by default, sits at the top of the panel, and stays
   visible once granted so it can be withdrawn as easily as it was given.

Reading which plugins exist, and enabling or disabling them, is not gated — none
of that executes anyone's code. With the installer off, the panel still shows the
exact command to run by hand, which is the zero-risk path and always available.

## The catalogue

The **Available** list in Settings → Plugins is the catalogue: a curated
directory of installable plugins, served from `GET /api/plugins/catalog`.

It is **bundled with Precursor, not fetched**. That works offline, adds no
network failure states, phones nothing home, and means every entry was reviewed
in a pull request before it shipped — at the cost of a newly listed plugin
arriving with the next release.

**One file is one plugin.** Each entry is a markdown page under
`website/plugins/`: its YAML frontmatter is the metadata, its body is the
documentation published at `/plugins/<id>` and bundled into the app's own
`/docs`. A page counts as an entry if — and only if — its frontmatter carries
`distribution`.

```yaml
---
title: My plugin              # display name (required)
description: Does a thing.    # one-line summary (required)
plugin: my-plugin             # entry-point name; must equal the file name
distribution: precursor-my-plugin  # PyPI project name (required)
homepage: https://github.com/you/precursor-my-plugin
author: you
license: MIT
tags: [github, notes]
contributes: [section, settings, mcp, api]
recommended: false            # maintainers set this
---
```

The build hook relocates that directory to `precursor/catalog` inside the wheel;
a source checkout falls back to `website/plugins`, exactly as the SPA and docs
bundles do.

> **`distribution` is a bare name, and it is enforced.** It is the only value
> ever handed to an installer, so it is validated against PEP 508's name
> grammar: no URL, no path, no `@ …` requirement, no extra, no version
> specifier. A catalogue able to say `pkg @ https://example.invalid/evil.whl`
> would turn a merged pull request into code execution on every machine that
> opened the panel. The check runs at load time *and* in
> `tests/test_plugin_catalog.py`, so a malformed entry fails CI rather than
> shipping; at runtime an invalid entry is logged and skipped, because one bad
> file must never take the panel down.

Installing from the catalogue calls the same gated endpoint as typing a package
name by hand. The catalogue is a shortcut to a name, not a second way in. With
the in-app installer off, an entry's button reveals the exact command for this
environment on the card itself, and copies it, so the zero-risk path is one
click rather than a hunt.

To get a plugin listed, add the file and open a pull request — the checklist is
`website/plugins/submitting.md`.

## Versioning a plugin

A plugin versions **independently of the host**. Precursor is CalVer
(`YYYY.M.MICRO`) from its own git tags, and a plugin is free to do the same from
its own — releasing when it has something to release, not when core does:

```toml
[build-system]
requires = ["hatchling", "hatch-vcs"]

[project]
dynamic = ["version"]

[tool.hatch.version]
source = "vcs"
```

Avoid a static version. It produces a byte-identical wheel filename on every
build, so any channel that advertises a URL rather than a version — the nightly
manifest, say — leaves uv finding the requirement already satisfied and skipping
the download. It also makes the plugin unpublishable, since PyPI rejects
re-uploading a version.

What a plugin *does* depend on is the host API it targets. `precursor` ships a
`py.typed` marker, so `precursor.plugin_api` type-checks against whatever
version is installed; state the minimum host you support in your README, and
don't depend on `precursor-ai` from your `[project] dependencies` — the host
imports you, and `precursor-ai[<your-extra>]` would become a cycle.

## Stability

The contract may evolve before 1.0. We keep breakage to a minimum, bump
`PLUGIN_API_VERSION` / `HOST_API_VERSION`, and call it out in release notes.

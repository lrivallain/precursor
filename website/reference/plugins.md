---
title: Plugin reference
---

# Plugin reference

The contract for extending Precursor. For installing and managing plugins, see
the [Plugins guide](/features/plugins). The worked example is
[`precursor-kanban`](https://github.com/lrivallain/precursor-kanban).

A plugin is **one Python package** that can contribute:

| Contribution | Registered with | Result |
| --- | --- | --- |
| **API routes** | `registry.add_router(...)` | FastAPI routes, conventionally under `/api/<plugin>` |
| **A section** | `registry.add_section(...)` + a built ES module in the wheel | sidebar rail entry, home card, ⌘K entry, route at `/<id>` |
| **A settings page** | `registry.add_settings_page(...)` | its own page in Settings, with a namespaced store |
| **MCP tools** | `registry.add_mcp_server(...)` | a server in the MCP catalogue, with core's toggles |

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

Import only from **`precursor.plugin_api`**, the stable surface;
`precursor.backend.*` is internal.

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
    registry.add_section(id="my-plugin", title="My section")  # order=100 by default; core uses 0-99
    registry.add_settings_page(title="My plugin")
    registry.add_mcp_server(name="tools", module="my_pkg.mcp_server")
```

- The entry-point name is the **plugin id** and the namespace for everything it
  registers. Calls outside `register()` raise.
- Discovery runs **once per process** in `create_app()`, before the SPA
  catch-all. A plugin that raises is recorded with its error, shown in
  **Settings → Plugins**, and never crashes the host.

### What `plugin_api` gives you

| Export | Use |
| --- | --- |
| `PluginRegistry`, `FrontendExtension` | registration |
| `get_session`, `SessionLocal` | DB session in a route / outside a request |
| `get_settings`, `Settings` | process settings |
| `get_plugin_settings`, `read_plugin_settings`, `write_plugin_settings` | the plugin's own [settings](#settings-pages) |
| `Topic` | the topic model |
| `GitHubClient`, `GitHubInsufficientScopeError`, `GitHubRepoNotAccessibleError`, `IssueDetail`, `IssueComment`, `IssueLabel` | GitHub access and shared read models |
| `require_github_repo`, `require_github_token`, `resolve_github_token`, `resolve_global_github_repo`, `resolve_issue_associations_enabled` | the same guards and resolvers core uses, so errors match |
| `ensure_chat`, `ConversationRef` | a chat the plugin owns (created on first use or after a delete or archive, its system prompt re-applied; commits) |
| `append_message`, `recent_messages`, `append_chat_message`, `recent_chat_messages`, `ChatLine` | the plugin's lines in any topic or chat (a `ConversationRef`, or a chat id for the `_chat_` forms), read back with their `kind`; `kind=` marks who said a line ([message kinds](#message-kinds)) |
| `plugin_conversations`, `PluginConversation` | the topics and chats holding a line under the plugin's kinds (`"my-plugin."`), latest activity first, with their last activity time: the conversations it took part in |
| `recent_conversations`, `search_content` | the topics and chats touched last; IQ's cited excerpts for a query |
| `find_reference`, `message_reference`, `Reference` | turn an in-app link, a public id, a live session's slug or a ```canvas block back into a reference (`kind` topic, chat, agent, `live`, `canvas` or `message`, with its `url`), shaped like `ConversationRef` |
| `conversation_canvases`, `find_canvases`, `get_canvas`, `read_canvas_text`, `embed_canvas`, `CanvasEntry` | a topic's or chat's canvases (moved ones included), canvases found through IQ, one resolved from its fence, the words it shows; `embed_canvas` shows an existing canvas in another topic or chat (an assistant message with its fence, which follows moves) |
| `read_live_session`, `LiveSessionDigest`, `LiveInsight`, `TranscriptLine` | a live session's summary, notes, insights and last transcript lines, by id or slug |
| `start_conversation`, `PluginConversationError` | hand a subject over to a new topic, chat or agent (its turn is queued when the run limit is full) |
| `find_conversation`, `read_conversation`, `send_to_conversation` | look up a topic, chat or agent by public id, read its last lines, send it a turn (a busy topic or chat is waited for) |
| `search_hits`, `SearchHit` | IQ's matches (kind, title, excerpt, link) for the plugin's own display |
| `ask_assistant`, `AssistantAnswer`, `ConversationLLMSelection` | one turn of the app's assistant in any topic or chat (or a chat id), with its history and the user's MCP servers; of Precursor's own server it keeps the workspace file and [canvas](/features/canvas) tools, so it can draw or edit a canvas in the conversation; tells when a tool awaits approval (no unattended deadline, even in a topic); a turn past its `timeout` is stopped; `kind=` stores the prompt with a [message kind](#message-kinds); `on_text=` hears the reply as it streams, `servers=` keeps only some of the enabled tool servers, `model_prompt=` is what the model reads instead of the stored prompt, `model=` a model for this turn only (the conversation keeps its own) |
| `pending_approvals`, `decide_approval`, `resume_assistant`, `PendingApproval` | carry on a turn of a topic or chat parked on an approval: what waits (for the model's own `request_approval`, its `action`, `reason` and `risk`), answer one call as the approval card does, then run the rest of the turn headless (`on_text=`, `servers=`, `timeout=`, `model=`, may park again; a stopped or failed turn raises) |
| `create_chat`, `owned_chats`, `rename_chat`, `archive_chat`, `discard_chat`, `OwnedChat` | chats a plugin starts and lists (one per session, say), limited to its own; `discard_chat` deletes one nothing was said in, with its canvases |
| `tool_servers`, `ToolServer`, `ToolInfo` | the user's enabled tool servers and the tools an `ask_assistant` turn can call (read-only or not, with their arguments), so a plugin's model knows when to delegate or what to read with `call_tool` |
| `call_tool` | one read-only tool of an enabled server, no model involved, for a topic or chat (a `ConversationRef` or a chat id); refuses tools that may change data and calls that conversation's approval rules would hold |
| `generate_text`, `LLMCallFailed` | one tool-less completion with the app's chat model |
| `write_html_canvas`, `CanvasRef`, `CanvasError`, `canvas_guide` | store an HTML canvas of an existing conversation (embed block, `/raw` URL; refuses a moved canvas) and the guide for writing one |
| `resolve_speech_service_auth`, `SpeechServiceAuth`, `SpeechAuthError` | host and headers (key, or an Azure CLI Entra token lasting about an hour) to call the Azure Speech resource from the backend; fetch per connection, never send to the browser |
| `PLUGIN_API_VERSION` | currently **1**; bumped on breaking changes |

`precursor` ships `py.typed`, so `plugin_api` type-checks against the installed
wheel.

## MCP tools

```python
registry.add_mcp_server(name="board", title="Kanban boards", module="my_pkg.mcp_server")
```

The server runs as `<running interpreter> -m my_pkg.mcp_server` with the app's
environment forwarded (same DB, settings, credentials). Use `url=` for a hosted
`streamable_http` server instead. Write it with the MCP SDK's `MCPServer` and
expose `main()`:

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

::: warning Target MCP 2
The server runs in Precursor's environment, so it gets Precursor's SDK:
**`mcp>=2.2,<3`**. MCP 2 renamed `FastMCP` to `MCPServer`
(`mcp.server.fastmcp` no longer imports), so MCP 1 plugins fail at startup.
Declare `mcp>=2.2,<3` yourself. See the
[MCP v2 migration guide](https://py.sdk.modelcontextprotocol.io/v2/migration/).
:::

The server is registered as `<plugin_id>.<name>` and appears in **Settings → MCP
servers** attributed to the plugin. Keep server and tool names as they are: core
generates provider-safe aliases for the model and routes calls back.

## Frontend

The UI is a **separate ES module shipped in the wheel**, imported at runtime
from `/api/plugins/<id>/assets/index.js`. The URL carries the file's
modification time (`?v=…`) and the bundle is served with `Cache-Control: no-cache`
and an `ETag`, so a normal reload picks up a new build and an unchanged file
costs a `304`.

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
  newLabel: "Add a project",                      // optional "New …" button…
  onNew: (host) => host.openSettings("my-plugin"), // …shown only with onNew
});
```

- `id` is the top-level URL segment (keep it URL-safe); the section owns every
  path under it.
- A registered section **always appears**. If it needs setup, say so in `Main`
  rather than hiding.
- `Provider` wraps the shell while the section is active: put shared state
  there, since `Sidebar` and `Main` render in different subtrees.
- A registration without a matching backend descriptor renders nothing.

### Settings pages

```python
registry.add_settings_page(title="My plugin")  # id defaults to the plugin id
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

In the Settings panel the hook's draft joins the panel's form: the footer's
**Save** writes it with core's settings, closing with it pending asks first, a
failed save shows in the footer under the page's label, and the draft survives
switching tabs until the panel closes. `sharedSave` is `true` there, so the page
can drop its own Save button; `save()` keeps working for a page that keeps one.
Elsewhere, or on an older host, `sharedSave` is `false` or missing.

A page that throws is replaced by a message (see the console, turn the plugin
off under **Plugins**) and the rest of the panel stays usable; its unsaved draft
is dropped. Reopening the tab tries the page again.

Values are **one opaque JSON document per plugin** at
`/api/plugins/installed/<id>/settings` (`plugin.<id>` in the settings table).
`PUT` replaces the whole document. The backend reads the same document:

```python
from precursor.plugin_api import get_plugin_settings, read_plugin_settings, write_plugin_settings

values = await get_plugin_settings("my-plugin")  # own session; works in the MCP subprocess
values = await read_plugin_settings(session, "my-plugin")  # inside a request
await write_plugin_settings(session, "my-plugin", {**values, "x": 1})  # replaces it, commits
```

::: warning Don't put secrets in there
The document is returned to the client verbatim: core can't know which key is a
credential, so nothing is redacted.
:::

### Renaming a section or settings page

A plugin whose name is a user setting can relabel its section and settings
page after loading:

```ts
import * as host from "@precursor/host";

host.updateSection?.("my-plugin", { label: name, openLabel: `Open ${name}` });
host.updateSettingsPage?.("my-plugin", { label: name });
```

`updateSection` takes any of `label`, `description`, `openLabel`, `keywords`
and `newLabel`; fields left out keep their value. The sidebar, home card,
command palette, tab bar, window title and Settings tab list follow in every
mounted tab without a reload. Registering the section again with the same id does
the same. An unknown id is ignored with a console warning. Both are newer than
`HOST_API_VERSION` 2: call them with `?.`.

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

A plugin's lines stored with `append_message(..., kind="my-plugin.voice")`,
and a prompt it hands over with `ask_assistant(..., kind="my-plugin.delegated")`,
carry that kind in the topic's or chat's messages; the frontend names their
sender, in a topic as in a chat:

```tsx
import * as host from "@precursor/host";

// One kind per speaker; icon takes { size?, className? }.
host.registerMessageKind?.("my-plugin.voice", { label: "My assistant", icon: Orb });
host.registerMessageKind?.("my-plugin.heard", { label: "You, spoken" });
```

Newer than `HOST_API_VERSION` 2: call it through the namespace, since a named
import an older host lacks stops the bundle from loading.

| Rule | |
| --- | --- |
| Format | `<plugin>.<name>`: lowercase letters, digits, `-`, `_`; at most 32 characters (else `PluginConversationError`; `registerMessageKind` ignores it). Core's kinds never hold a dot. |
| Model, IQ, timeline | the row is read by its role; a `user` row opens a turn and can be rewound |
| Chat view | label and icon on user and assistant rows; the assistant's own turns are named **Precursor** in a chat holding plugin rows (among those loaded); an unregistered kind shows its role's label |
| Bubble | every bubble shows its author: an icon in its top corner and a 3 px coloured edge on that side (user: avatar, accent colour; assistant: logo, instance colour), which the fields below change for a kind |

Optional fields of the sender, drawing the kind's author on its bubbles (an
older host ignores them):

```tsx
host.registerMessageKind?.("my-plugin.heard", { label: "You, spoken", avatar: "user", badge: Mic });
host.registerMessageKind?.("my-plugin.delegated", {
  label: "My assistant", avatar: Orb, tone: "#7c3aed", badge: PrecursorMark, replyBadge: Orb,
});
```

| Field | Effect |
| --- | --- |
| `avatar` | the corner icon (20 px): a component, or `"user"` / `"assistant"` for core's icon and colour; defaults to `icon`, else the role |
| `tone` | the edge colour with the kind's own avatar, any CSS colour; otherwise the role's |
| `badge` | a badge at the icon's bottom right (10 px): the channel the row came through |
| `replyBadge` | that badge on the assistant's replies in the turn a row of this kind opens, the one being written included |

### `SectionHost`

Every section component receives `host`:

| Field | Purpose |
| --- | --- |
| `segments` | path segments after the section root |
| `hash` | URL hash without `#` |
| `navigate(segments, hash?, { push })` | rewrite the section-relative URL (idempotent) |
| `openTopic(id)` | leave the section and open a topic |
| `openSettings(pageId?)` | open Settings, optionally on a plugin page |
| `setPageTitle(title)` | browser tab title (`<title> · <label> · Precursor`); `null` resets. Newer than `HOST_API_VERSION` 2: call as `host.setPageTitle?.(…)` |
| `openChat(chatId)`, `openAgent(agentId)` | open a chat or an agent. Newer than `HOST_API_VERSION` 2: call as `host.openChat?.(…)` |
| `settings` | app settings, `null` while loading |

### `@precursor/host`

The one module a plugin imports from. It re-exports the host's **own** React,
`react/jsx-runtime`, `react-dom` portals, the registry, the HTTP client (`api`,
`request`, `apiErrorMessage`) and shared UI (`Modal`, `Markdown`, `EmptyHero`,
`IssueLabelChip`, `ContextMenu`, `useConfirm`, `Select`, …). `HOST_API_VERSION` is
currently **2** and moves independently of `PLUGIN_API_VERSION`.

There must be **exactly one React on the page**, so bundles mark these
specifiers external and an import map in `index.html` points them at the host's
`host-runtime.js`.

### Conversations in a section

A section holding a conversation reuses the app's chat view and joins its
composer instead of rendering a transcript of its own.

`ChatView` shows a chat by its public id as the Chats section does (messages,
streaming, tool calls, approvals, canvases, composer), kept current from the
event bus and marked read while on screen. It doesn't touch the route. Give it
a flex parent with a height.

| Prop | Purpose |
| --- | --- |
| `publicId` | the chat's `public_id` |
| `stats` | show the usage rail (when the user's setting has it on); off by default |
| `onArchived()` | the chat was archived from its composer |

`registerComposerPlugin({ id, Strip?, onSend?, actions? })` joins the composer of every
topic and chat and returns an unregister function:

| Field | Purpose |
| --- | --- |
| `id` | unique; registering it again replaces the entry |
| `Strip` | rendered above the composer with `{ conversation, host }` (`conversation`: `kind`, `id`, `publicId`; `host`: an overlay's host, to open a topic, chat or agent, absent on an older host), for live state; return `null` elsewhere. A strip that throws renders nothing |
| `onSend(text, conversation)` | offered the typed text before the normal send, may be async; `true` = taken (composer clears, no assistant turn), `false` = normal send. First `true` wins; a throw counts as `false` |
| `actions` | icon buttons in the composer's toolbar, next to the microphone: `{ id, label, icon, run(conversation, host), visible?(conversation) }`. `label` is the tooltip and accessible name; `run` (may be async) gets the conversation and an overlay's host on click or keyboard activation, and a throw or rejection is logged; `visible` returning `false` hides the button there (checked on render and when a composer plugin registers: register the same entry object again to re-check after your own state changes). Malformed entries are skipped and logged. Newer than `registerComposerPlugin`: an older host ignores it |

Slash commands and messages with attachments always take the normal send. Text
typed while a handler runs stays in the composer.

`ChatView` and `registerComposerPlugin` are newer than `HOST_API_VERSION` 2:
import the module as a namespace and use them only if present
(`const { ChatView } = precursor;` then `ChatView ? … : fallback`). A named
import of a missing export fails when the module loads, which drops the whole
plugin on an older host.

```tsx
import * as precursor from "@precursor/host";

precursor.registerComposerPlugin?.({
  id: "jarvis",
  Strip: ({ conversation }) => (isLive(conversation.publicId) ? <Heard /> : null),
  onSend: (text, { publicId }) => isLive(publicId) && (say(text), true),
  actions: [{ id: "talk", label: "Talk about this", icon: AudioLines, run: (c) => startVoice(c) }],
});
```

### Message actions

`registerMessageAction` adds an icon button to the action bar under a message,
after the copy buttons, in every topic and chat. `run` gets the message
(`id`, `publicId`, `role`, `kind`, `content` as raw markdown, and its
`conversation`) and an overlay's host. Without `visible`, the button shows on
assistant replies only; with it, the plugin picks the messages, user prompts
included. The button ignores clicks until `run` settles, so start something
long (audio) and return, and a second click can stop it; `active` draws the
button pressed on the message the plugin is at work on. A throwing `visible`
or icon is logged and hidden; a throwing `run` is logged. Newer than
`HOST_API_VERSION` 2:

```tsx
import * as host from "@precursor/host";

host.registerMessageAction?.({
  id: "jarvis.read-aloud",
  label: "Read aloud",
  icon: Volume2,
  run: (message) => player.toggle(message.publicId, message.content),
  visible: (m) => m.role === "assistant" && m.content.trim() !== "",
  active: (m) => player.playing === m.publicId, // register again when it changes
});
```

### Building a plugin frontend

Emit one ES module, `index.js`, into `<import package>/web/`:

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

Match the host's React **major**.

::: warning `web/` is a build product
Generate it into the Python package so it ships in the wheel; don't commit it.
Without it the section is advertised but nothing loads (Settings → Plugins
flags this).
:::

Two things fail silently outside a host repository:

**Declare `@precursor/host` yourself.** Nothing is installed for it (the import
map supplies it), so write an ambient declaration for what you import:

```ts
// types/precursor-host.d.ts
declare module "@precursor/host" {
  import type { ComponentType, ReactNode } from "react";
  export const HOST_API_VERSION: number;
  export function registerSection(section: SectionPlugin): void;
  export function request<T>(path: string, init?: RequestInit): Promise<T>;
  // …only what you actually import.
}
```

**Ship your own Tailwind utilities.** The host never scans your compiled
sources, so build the utilities into your bundle, mapped onto the host's theme
variables:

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

### Bundling into core instead

For a plugin living in this repository with no separate release:
add a folder under `frontend/src/plugins/` whose entry calls `registerSection`
at module scope, and import it from `frontend/src/plugins/index.ts`. The backend
descriptor still decides whether it renders.

## Installing, enabling, removing

User-facing behaviour is in the [Plugins guide](/features/plugins#installing-one).
Mechanics:

- **Disable** removes descriptors (UI), makes routes answer `404` and drops MCP
  servers, live.
- **Install** runs the installer out-of-process, then re-execs Precursor: entry
  points and routers are bound at startup.
- The backend detects which installer owns the instance (`uv tool`, `uv pip`,
  `pip`) and reports the command that works.

### How an install persists

A `uv tool` environment is rebuilt from the requirements in its
`uv-receipt.toml`. Precursor reads the receipt before every rebuild and restates
the host's extras, its pinned wheel and every plugin installed alongside, so a
plugin needs **no entry in core's metadata** (the `kanban` extra is only a
convenience).

- `precursor service update` carries plugins across. A same-commit plugin wheel
  published with a release wins over the plain name.
- If a plugin can't be served, the update retries without it and says so.
- Adding or removing a plugin on a **nightly** host re-points the host at the
  current nightly wheel (the old one is deleted when the release is replaced);
  the response's `host_upgrade` reports it.
- Upgrading one plugin uses `--upgrade-package <plugin>` and restates the rest.

With `uv pip` / `pip`, Precursor's own requirements (without its extras) are
passed as a **constraints file**, so a plugin can't downgrade core
dependencies. Removing a distribution that wasn't installed alongside the tool
(a dependency of Precursor or an extra) is refused: disable it instead.

### Why installing is opt-in

Installing runs third-party code with Precursor's privileges and Precursor has
no authentication. Install, upgrade, uninstall and restart require all three:

1. the app is **bound to loopback**;
2. the request **addresses** that bind: the `Host` header is checked and a
   cross-site `Origin` rejected (a bind address alone doesn't stop DNS
   rebinding);
3. **Settings → Plugins → "Let Precursor install packages for me"** is on (off
   by default).

Listing, enabling and disabling are not gated. With the installer off, the
panel shows the exact command to run.

## The catalogue

`GET /api/plugins/catalog` serves the **Available** list from the bundled
directory `website/plugins/` (shipped in the wheel as `precursor/catalog`; a
checkout reads `website/plugins`). One markdown file per plugin: frontmatter is
the metadata, the body is the page at `/plugins/<id>`. Only files whose
frontmatter has `distribution` are entries.

```yaml
---
title: My plugin              # required
description: Does a thing.    # required, one line
plugin: my-plugin             # entry-point name; must equal the file name
distribution: precursor-my-plugin  # PyPI project name (required, bare)
homepage: https://github.com/you/precursor-my-plugin
repository: https://github.com/you/precursor-my-plugin  # exactly https://github.com/<owner>/<repo>
author: you
license: MIT
tags: [github, notes]
contributes: [section, settings, mcp, api]
recommended: false            # maintainers set this
---
```

`distribution` is the only value handed to an installer, so it must match PEP
508's **bare name** grammar (no URL, path, `@`, extra or version). This is
checked at load time (an invalid entry is logged and skipped) and in
`tests/test_plugin_catalog.py`. Installing from the catalogue calls the same
gated endpoint as typing a name.

To get listed, see [Submitting a plugin](/plugins/submitting).

## Versioning a plugin

Version independently of the host, from your own git tags:

```toml
[build-system]
requires = ["hatchling", "hatch-vcs"]

[project]
dynamic = ["version"]

[tool.hatch.version]
source = "vcs"
```

Avoid a static version: identical wheel filenames make uv skip downloads from
URL-based channels (like the nightly manifest), and PyPI rejects re-uploads.

State the minimum host version in your README. **Don't depend on
`precursor-ai`** in `[project] dependencies`: the host imports you, and
`precursor-ai[<your-extra>]` would form a cycle.

## Stability

The contract may change before 1.0. Breaking changes bump `PLUGIN_API_VERSION`
or `HOST_API_VERSION` and are called out in release notes. Only `section` and
`settings-page` descriptors have mount points today; generic slot extensions
(`add_frontend_extension` + `registerRenderer`) are defined but not yet rendered
anywhere.

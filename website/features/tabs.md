---
title: Tabs
---

# Tabs

Work on several things at once in one window: a topic, a chat, an agent run
and a workspace file, each in its own tab, each kept exactly as you left it.

<Screenshot src="/screenshots/tabs.png" alt="Precursor with three tabs across the top of the window: a topic, a chat and an agent, each with its section colour and a status dot" caption="The tab bar sits above everything; each tab keeps its own section, selection, draft and scroll; the dots tell you which one needs you." />

## Opening tabs

| From | How |
| --- | --- |
| Anywhere | **t** then **n** (when you aren't typing), **⌘T** in the installed app, **+** or a double click on the tab bar's empty space, or **New tab** in ⌘K opens a tab on the home launcher. |
| The sidebar | **⌘-click** (Ctrl-click) or middle-click on a topic, chat, live session, agent, workflow or step plan opens it in a background tab; so does **Open in new tab** in its right-click menu. |
| A link in a message, canvas or panel | **⌘-click** (Ctrl-click) or middle-click opens it in a background tab. |
| A ⌘K search hit | **⌘-click** (Ctrl-click) or middle-click opens it in a background tab, with the search highlighted there. |
| A deep link, a bookmark, a notification | Opens in a tab, or brings up the tab that already shows it. |
| ⌘K, a notification, an "open" link | If another tab already shows that topic, chat or agent, that tab comes forward instead of a duplicate. |

With a single tab, Precursor looks and behaves as it always did: the tab bar
only appears once a second tab is open.

## The tab bar

The bar runs across the top of the window, above the sidebar, since each tab has
its own sidebar and section. Each tab shows its section colour, the title
of what it shows, and a dot when it needs a look:

| Dot | Meaning |
| --- | --- |
| Amber | Waiting on you: a tool approval, an agent that asks a question, or a workflow step to approve. |
| Pulsing | A reply is streaming, or an agent or a workflow is running. |
| Green | An agent finished with something new to read, or a workflow run finished. |
| Red | A workflow run failed. |
| Blue | Unread replies. |

A workflow's green or red dot clears once you have looked at its tab.

The window title counts the tabs waiting on you (🔔2). Right-click a tab to
**Pin** it (pinned tabs sit first and are never unloaded), **Close other tabs**
or **Reopen closed tab**. Drag tabs to reorder them (a line shows where the tab will land, as when
reordering the sections in the sidebar); middle-click closes one.
The ⌘K palette lists the other tabs (**Go to tab**) and the tab commands:
**New tab**, **Close tab**, **Reopen closed tab** and **Go to tab…**, which
narrows the palette to the tabs.

On a phone there is no bar: the header shows the tab count, which opens a sheet
listing the tabs.

## Side by side

Split the window into panes, left to right, to follow an agent run while you
write in a chat, or read a topic next to a workspace file. Each pane has its
own tab bar, like editor groups in a code editor, and any section can sit in
any pane.

<Screenshot src="/screenshots/tabs-split.png" alt="Precursor split into two panes: a topic on the left, a chat on the right with an Agents tab next to it, each pane with its tab bar on top and its own sidebar" caption="Two panes, each with its own tabs, and each tab with its own sidebar. The focused pane (the right one here, with the coloured line above its tabs) drives the address bar and the shortcuts." />

| To | Do |
| --- | --- |
| Open something to the side | **Open to the side** in a sidebar item's or a tab's right-click menu, or **⌥-click** (Alt-click) the item or a link. It opens in the pane right of the focused one, or in a new pane. |
| Split the tab on screen | **t s**, or **Open tab to the side** in ⌘K. |
| Move between panes | Click in a pane, or **t ←** / **t →**. |
| Move a tab to another pane | **Move to left pane**, **Move to right pane** or **Move to new pane on the right** in the tab's right-click menu or in ⌘K, **t ⇧←** / **t ⇧→**, or drag it (below). The tab moves as it is, draft, scroll and open editors included, and the focus follows it. A pane left without tabs closes. |
| Drag a tab to another pane | Drag it onto that pane's tab bar: a mark shows where it lands. Within one bar, dragging reorders the tabs. |
| Drag a tab into a new pane | Drag it onto the left or right edge of the main area: the edge lights up with the place the new pane takes. An edge shows only when the pane there is wide enough to halve. |
| Resize panes | Drag the line between them. |
| Close a pane | Close its last tab; its neighbour takes the space. **Reopen closed tab** brings the tab back in its pane. |

The tab bars sit side by side across the top of the window, each over its
pane. Below it, each pane shows its tab as it would on its own, sidebar
included: collapse a tab's sidebar to give its pane more room. One pane is
**focused**: it drives the address bar, the window title, ⌘K and the keyboard
shortcuts. The other panes stay live: replies
stream, lists refresh and a conversation you can see is marked read. The same
topic or chat can be open in two panes, each with its own scroll and panes;
its status dot and the window's count of tabs waiting on you count it once.
Both copies share one composer: what you type in one shows in the other as
you type (the caret stays where you are), and so do attachments, uploads in
progress included. Sending from either copy clears the draft in both, and
removing an attachment in one removes it from both. A rewind or an
**Edit & resend** confirmed in one copy applies to both, with one undo, and
sending from either copy commits it first. Unsent attachments are
deleted only once no copy of the conversation is left open.

How many panes fit depends on the window's width: a pane splits only into two
panes of at least 360 pixels. When the focused pane is too narrow and has no
pane on its right, **Open to the side**, **t s** and **Move to new pane** are
not offered, and ⌥-clicking a sidebar item opens it as a plain click. Panes,
their tabs and their widths survive a reload. On a phone only the focused pane
shows, and the tab sheet lists the tabs pane by pane.

## What a tab keeps

Switching back to a tab is instant: its composer draft and attachments, scroll
position, open panes and editors are as you left them, and a reply that
streams or a [live recording](/features/live-sessions) that runs in a hidden
tab keeps going. A hidden tab stops polling (the agent dashboard, a running
workflow or step plan) and catches up when you show it; live updates still
reach it. **Back** and **Forward** move through the active tab's own
history only.

To save memory, at most **6** tabs stay loaded (**Settings → Appearance → Tabs
kept open**). Past that, the tab you used least recently is unloaded: it keeps
its link and reloads it when you come back. Pinned tabs and the tabs on screen
in every pane are never unloaded.

## Windows, reloads and links

- A reload keeps the window's tabs and lands on the same tab.
- Each window has its own tabs. A new window opened on the home page restores
  the tabs of the last window you closed (reloading a window doesn't count as
  closing it); a new window opened on a link starts with that tab only.
- Links don't change: no tab id is ever added to a URL, so shared links,
  bookmarks and notifications keep working.

## Keyboard

Press **t**, then a key, when you aren't typing in a field. It works the same
on every platform, in a browser tab and in the installed app. After **t**, a
hint lists the keys; it goes away after a second and a half.

| Keys | Action |
| --- | --- |
| **t n** | New tab |
| **t w** | Close the tab |
| **t u** | Reopen the last closed tab |
| **t 1…9** | Go to a tab (**9**: the last one) |
| **t ]** / **t [** | Next / previous tab |
| **t t** | Go to tab… (the ⌘K palette, narrowed to the tabs) |
| **t s** | Open the tab to the side (split) |
| **t ←** / **t →** | Focus the pane on the left / right |
| **t ⇧←** / **t ⇧→** | Move the tab to the pane on the left / right (a new pane if there is none) |

From inside a text field, use the same commands in the ⌘K palette.

The browser keeps **⌘T**, **⌘W**, **⌘1…9** and **⌃Tab** for its own tabs, and
Precursor never takes them there. Installed as an app, the window gets them
too:

| Installed app | Action |
| --- | --- |
| **⌘T** | New tab |
| **⌘W** | Close the tab (with one tab, it closes the window as before) |
| **⌘⇧T** | Reopen the last closed tab |
| **⌘1…9** | Go to a tab (**9**: the last one) |
| **⌃Tab** / **⌃⇧Tab** | Next / previous tab |

On Windows and Linux, the installed app uses **Ctrl** for ⌘ (Ctrl+T, Ctrl+W,
Ctrl+1…9, Ctrl+Tab). See all [keyboard shortcuts](/features/keyboard-shortcuts).

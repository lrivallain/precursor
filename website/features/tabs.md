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
| Anywhere | **⌘T** in the installed app (**⌥T** in a browser on a Mac), or **+** in the tab bar, opens a tab on the home launcher. |
| A link in a message, canvas or panel | **⌘-click** (Ctrl-click) or middle-click opens it in a background tab. |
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
| Amber | Waiting on you: a tool approval, or an agent that asks a question. |
| Pulsing | A reply is streaming or an agent is running. |
| Green | An agent finished with something new to read. |
| Blue | Unread replies. |

The window title counts the tabs waiting on you (🔔2). Right-click a tab to
**Pin** it (pinned tabs sit first and are never unloaded), **Close other tabs**
or **Reopen closed tab**. Drag tabs to reorder them (a line shows where the tab will land, as when
reordering the sections in the sidebar); middle-click closes one.
**Go to tab** rows in the ⌘K palette list the other tabs.

On a phone there is no bar: the header shows the tab count, which opens a sheet
listing the tabs.

## What a tab keeps

Switching back to a tab is instant: its composer draft and attachments, scroll
position, open panes and editors are as you left them, and a reply that
streams or a [live recording](/features/live-sessions) that runs in a hidden
tab keeps going. **Back** and **Forward** move through the active tab's own
history only.

To save memory, at most **6** tabs stay loaded (**Settings → Appearance → Tabs
kept open**). Past that, the tab you used least recently is unloaded: it keeps
its link and reloads it when you come back. Pinned tabs and the active tab are
never unloaded.

## Windows, reloads and links

- A reload keeps the window's tabs and lands on the same tab.
- Each window has its own tabs. A new window opened on the home page restores
  the tabs of the last window you closed (reloading a window doesn't count as
  closing it); a new window opened on a link starts with that tab only.
- Links don't change: no tab id is ever added to a URL, so shared links,
  bookmarks and notifications keep working.

## Keyboard

The browser keeps **⌘T**, **⌘W**, **⌘1…9** and **⌃Tab** for its own tabs, and
Precursor never takes them there. Installed as an app, the window gets them.
On a Mac, the **⌥** keys also work in a browser, when you aren't typing in a
field.

| Installed app | In a browser, on a Mac | Action |
| --- | --- | --- |
| **⌘T** | **⌥T** | New tab |
| **⌘W** | **⌥W** | Close the tab (with one tab, **⌘W** closes the window as before) |
| **⌘⇧T** | **⌥⇧T** | Reopen the last closed tab |
| **⌘1…9** | **⌥1…9** | Go to a tab (**9**: the last one) |
| **⌃Tab** / **⌃⇧Tab** | **⌥]** / **⌥[** | Next / previous tab |

On Windows and Linux, the installed app uses **Ctrl** for ⌘ (Ctrl+T, Ctrl+W,
Ctrl+1…9, Ctrl+Tab). In a browser there, where Alt+digit already switches the
browser's tabs, use the tab bar, middle click and **Go to tab** in the ⌘K
palette. See all [keyboard shortcuts](/features/keyboard-shortcuts).

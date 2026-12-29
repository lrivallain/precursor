---
title: Quick prompt
---

# Quick prompt

Start a chat or an agent on any instance from anywhere, with a global shortcut,
without opening Precursor first.

## Opening it

Press **⌥⇧Space** (**Alt+Shift+Space** on Windows) in any app, or pick
**Quick prompt…** in the [menu-bar icon](/features/background-app#the-menu-bar-icon)'s
menu. A bar opens near the top of the screen, over whatever you were doing.
`precursor quick` opens it from a terminal too.

The bar looks like the message box in the app, with two choices instead of the
model and role pickers:

- **The instance.** Its name, under the prompt, picks another one (or
  press **⌘1**…**⌘9**, **Ctrl+1**…**Ctrl+9** on Windows and Linux); the
  Precursor logo at the start of the bar takes the instance's colour, and so
  do the bar's border, cursor and send button: you see where the prompt goes
  before sending.
  A stopped instance is dimmed: it starts when you send. An instance run in a
  terminal (`precursor` in the foreground) can't be reached from the bar: stop
  it there, and the bar starts it in the background when you send. One still
  starting is waited for a few seconds.
- **Chat or agent** (**Tab** switches). An agent needs nothing more than the
  prompt; it can also work in a topic, picked from the **No topic** menu once
  the instance runs. When Agents mode is off on that instance, the bar says so.

It opens on the instance and mode you used last, unless **Opens on** in
Precursor Manager's **Quick prompt** names one: on a laptop that is a
[satellite](/features/gateway#the-laptop-s-own-window-on-the-gateway) of an
always-on gateway, pick the satellite, and prompts go to the gateway.

| Key | Does |
| --- | --- |
| **Enter** | sends, closes the bar and opens the new chat or the agent's cockpit in the browser |
| **⌘Enter** (**Ctrl+Enter**) | sends and leaves it in the background |
| **Shift+Enter** or **Alt+Enter** | adds a line, as in the main composer |
| **Esc** | closes the bar (or the open menu) |

Once sent, the menu-bar icon posts a notification saying what went where (*New
chat on work*). Sent in the background, the chat's first reply or the agent's
run goes on in the instance: open it from there whenever you like.

## Changing the shortcut

In [Precursor Manager](/features/background-app#precursor-manager), **Quick
prompt** at the bottom of the instance list shows the shortcut. Click it, then
click the shortcut field and press the keys: a letter, a digit, Space or F1-F12,
held with Ctrl, Alt or ⌘ (Win on Windows). Untick **Open it with a global
shortcut** to keep only the menu entry.

The dialog also says where the shortcut stands: working, waiting for the tray
to pick up a change (a few seconds), refused because another app already uses
it, or inactive because the tray isn't running. The shortcut belongs to the
menu-bar icon: it works while the icon runs (`precursor tray`, started at login
by the install script). The shortcut keeps the key you pressed by its place on
the keyboard, and names it as a US keyboard does (on AZERTY, the A key shows
as Q).

## Platforms

| Platform | Global shortcut |
| --- | --- |
| macOS | registered by the icon; no Accessibility permission needed |
| Windows | registered by the icon |
| Linux | none: bind `precursor quick` to a key in your desktop's keyboard settings (GNOME, KDE...) |

The bar is a small window of the system's web view, like Precursor Manager, so
it needs the same `tray` extra (see [Background app](/features/background-app#precursor-manager)).
The icon keeps it ready in the background, so it shows at once.

## See also

- [Background app](/features/background-app): the menu-bar icon and Precursor Manager
- [Several instances](/features/background-app#several-instances)
- [Agents](/features/agents-mode/)

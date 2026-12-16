---
title: Keyboard shortcuts
---

# Keyboard shortcuts

Press **?** anywhere, or pick **Keyboard shortcuts** in the ⌘K palette or in
the menu under your name (bottom of the sidebar), to see the list in the app.
It shows the keys that apply where you are: in a browser tab or the installed
app, on macOS or on Windows and Linux. On Windows and Linux, read ⌘ as
**Ctrl**.

## Anywhere

| Keys | Action |
| --- | --- |
| **⌘K** / **Ctrl+K** | Open the command palette: jump to a section or conversation, search, or press **Tab** to [ask IQ](/features/iq#ask-from-k). |
| **/** | Open the command palette. |
| **⌘⇧K** / **Ctrl+Shift+K** | Open the [IQ section](/features/iq#the-iq-section), using the selected text as the question. |
| **C** | Focus the message composer. |
| **N** | Start a new item in the current section: the same action as the sidebar's **+** button. It does nothing on the home launcher or in IQ. |
| **?** | Show the shortcut list. |
| **Esc** | Close the open dialog or menu. |

The single-key shortcuts (**/**, **C**, **N**, **?**, and the **t** sequences below) only fire when you aren't typing in
a field and no dialog is open, so they never swallow a keystroke you meant to
type.

## Tabs

Press **t**, then a key, when you aren't typing in a field. It works on every
platform, in a browser tab and in the installed app; a hint lists the keys
after **t** and the sequence cancels after a second and a half.

| Keys | Action |
| --- | --- |
| **t n** | New tab on the home launcher |
| **t w** | Close the tab |
| **t u** | Reopen the last closed tab |
| **t 1…9** | Go to a tab (**9**: the last one) |
| **t ]** / **t [** | Next / previous tab |
| **t t** | Go to tab… (the palette, narrowed to the tabs) |
| **t s** | Open the tab to the side (split) |
| **t ←** / **t →** | Focus the pane on the left / right |
| **t ⇧←** / **t ⇧→** | Move the tab to the pane on the left / right (a new pane if there is none) |
| **⌘-click**, middle click | Open a link, a sidebar item or a ⌘K hit in a background tab |
| **⌥-click** (Alt-click) | Open a link or a sidebar item to the side |

The ⌘K palette has the same commands (**New tab**, **Close tab**, **Reopen
closed tab**, **Go to tab…**, **Open tab to the side**, **Focus pane on the
left / right**, **Move to left / right pane**), for when you are in a text field.

Installed as an app, the window also gets the usual tab keys, which a browser
keeps for its own tabs:

| Installed app | Action |
| --- | --- |
| **⌘T** | New tab |
| **⌘W** | Close the tab |
| **⌘⇧T** | Reopen the last closed tab |
| **⌘1…9** | Go to a tab |
| **⌃Tab** / **⌃⇧Tab** | Next / previous tab |

See [Tabs](/features/tabs).

## Composer

| Keys | Action |
| --- | --- |
| **Enter** | Send the message; while a reply streams in a topic or chat, [add it to the running turn](/features/topics#adding-to-a-running-turn). |
| **Shift+Enter** (or **Option/Alt+Enter**) | Insert a newline. |
| **↑** / **↓** | Recall earlier messages. |
| **Esc** | Stop the reply that is streaming. |

## Command palette

| Keys | Action |
| --- | --- |
| **↑** / **↓** | Move through the results |
| **Enter** | Open the highlighted result |
| **0…9** | Open that numbered row (before you type) |
| **Tab** | Ask IQ the question you typed |
| **⌘-click**, middle click | Open a search hit in a background tab |

## Text and Markdown fields

| Keys | Action |
| --- | --- |
| **⌘B** / **⌘I** / **⌘E** | Bold, italic, inline code |
| **⌘K** | Link (in a Markdown field) |
| **⌘⇧X** | Strikethrough |
| **⌘Enter** | Submit the form: a new topic, a commit message, an edited reply, a workflow brief |
| **Esc** | Cancel an inline edit (a title, a reply) |

## Files and editors

| Keys | Action |
| --- | --- |
| **⌘S** | Save the open file or document |
| **+** / **−** / **0** | Zoom in, out or reset an image or text preview (also ⌘ + mouse wheel) |

## Plugins

An installed plugin can add shortcuts of its own (a voice assistant's
**⌘⇧J** to start a voice session, say). The **?** list shows them in a group
named after the plugin, while its section is enabled. They follow the same
rules as core's: they act in the focused tab, never while a dialog is open,
and a single key never fires while you type (nor takes Space or Enter from a
focused button). Core's shortcuts always win: a plugin can't take **⌘K**,
**?**, **Esc**, the **t** sequences or the installed app's tab keys. See
[Plugins](/reference/plugins#keyboard-shortcuts).

## Floating quick actions

<Screenshot src="/screenshots/quick-actions.png" alt="Floating quick actions menu with creation shortcuts" caption="Create from anywhere; drag the button to keep it within reach." />

The floating **Precursor** button (bottom right) opens creation shortcuts from
any section: **New chat**, **New topic**, **New agent**, **New live session**,
**New plan**, **New workflow** and **New workspace** (disabled features are
hidden). Each opens its usual creation form; nothing is created and no
recording is interrupted without confirmation. A plugin with a section of its
own can add a tile too (a voice assistant's **New voice session**, say); it
sits at the far end of the dock while the plugin's section is enabled.

Hover or click it to open the dock; the current section is marked with a dot.
On a touch screen, tap it: every tile shows its label, since there is no hover.
Hide the button with **Show the floating quick-actions button** in **Settings →
Appearance**.

| Keys (button focused) | Action |
| --- | --- |
| Drag, or **Alt + arrows** (**Shift** for small steps) | Move the button (position remembered per browser) |
| **Alt + Home** | Back to the bottom-right corner |
| **↑** / **↓**, **Home** / **End** | Move through the menu |
| **Enter** / **Space** | Pick an action |
| **Esc** | Close the menu |

In a browser tab, none of Precursor's shortcuts override the browser's
(**⌘/Ctrl** + **N**, **T**, **W**, **L**, **R**, **F**, **D**, digits, **⌃Tab**).
Installed as an app, the tab keys above take **⌘T**, **⌘W**, **⌘⇧T**,
**⌘1…9** and **⌃Tab**.

// The one registry of Precursor's keyboard shortcuts. The handlers read their
// keys from here (`matches`, `chord`, `leader`) and the "Keyboard shortcuts"
// dialog renders it, so the help can't drift from the code. A shortcut only a
// component knows about (a list's arrows, a dialog's Escape) is listed here
// too, for the help, without a matcher.

/** Where the app runs: the help shows the keys that apply there. */
export interface ShortcutContext {
  mac: boolean;
  /** Installed as an app (PWA), where the browser's tab keys reach the window. */
  installed: boolean;
}

/** What a `t` sequence does (lib/tabLeader.ts). */
export type LeaderAction =
  | { kind: "new" }
  | { kind: "close" }
  | { kind: "reopen" }
  | { kind: "goto"; n: number }
  | { kind: "cycle"; delta: 1 | -1 }
  | { kind: "pick" }
  | { kind: "split" }
  | { kind: "focus"; delta: 1 | -1 }
  | { kind: "move"; delta: 1 | -1 };

export type KeyLike = Pick<KeyboardEvent, "key" | "metaKey" | "ctrlKey" | "altKey" | "shiftKey">;

export type ShortcutGroupId = "anywhere" | "tabs" | "palette" | "composer" | "text" | "files" | "lists";

export interface Shortcut {
  group: ShortcutGroupId;
  /**
   * Key caps, one per element. `Mod` reads ⌘ on a Mac and Ctrl elsewhere,
   * `Shift`, `Ctrl` and `Alt` are shown per platform, `or` separates choices.
   */
  keys: string[];
  description: string;
  /** Only in the installed app, or only in a browser tab. */
  only?: "installed" | "browser";
  /** The key press, for the handlers that read it from here. */
  matches?: (e: KeyLike) => boolean;
  /** The installed app's chord, as `useTabShortcuts` names it. */
  chord?: string;
  /** The key after `t`, and what it does. */
  leader?: { key: string; action: LeaderAction };
}

// ⌘ or Ctrl, either accepted on every platform (as Monaco does), and nothing else.
function mod(key: string, shift = false) {
  return (e: KeyLike): boolean =>
    (e.metaKey || e.ctrlKey) && !e.altKey && e.shiftKey === shift && e.key.toLowerCase() === key;
}

function bare(key: string) {
  return (e: KeyLike): boolean => !e.metaKey && !e.ctrlKey && !e.altKey && e.key === key;
}

/**
 * The matchers core's shortcuts are built from, for plugins' (`registerShortcut`).
 * `modKey("j", true)`: ⌘ or Ctrl + Shift + J (the key in lower case), nothing
 * else held. `bareKey(" ")`: Space with no ⌘, Ctrl or Alt (Shift is the
 * character's own, as for `?`).
 */
export { mod as modKey, bare as bareKey };

const leader = (key: string, action: LeaderAction, description: string): Shortcut => ({
  group: "tabs",
  keys: ["T", key.toUpperCase()],
  description,
  leader: { key, action },
});

export const SHORTCUTS = {
  // Anywhere (lib/useGlobalShortcuts.ts). Bare keys never fire while typing.
  palette: { group: "anywhere", keys: ["Mod", "K"], description: "Open the command palette", matches: mod("k") },
  paletteSlash: { group: "anywhere", keys: ["/"], description: "Open the command palette (when not typing)", matches: bare("/") },
  askIQ: { group: "anywhere", keys: ["Mod", "Shift", "K"], description: "Ask IQ, using the selected text", matches: mod("k", true) },
  focusComposer: { group: "anywhere", keys: ["C"], description: "Focus the message composer (when not typing)", matches: (e) => bare("c")(e) && !e.shiftKey },
  newItem: { group: "anywhere", keys: ["N"], description: "Start a new item in the current section (when not typing)", matches: (e) => bare("n")(e) && !e.shiftKey },
  help: { group: "anywhere", keys: ["?"], description: "Show this list (when not typing)", matches: bare("?") },
  escape: { group: "anywhere", keys: ["Esc"], description: "Close the open dialog, menu or panel" },

  // Tabs: the `t` sequence (lib/tabLeader.ts), everywhere, outside text fields.
  tabNew: leader("n", { kind: "new" }, "New tab"),
  tabClose: leader("w", { kind: "close" }, "Close the tab"),
  tabReopen: leader("u", { kind: "reopen" }, "Reopen the last closed tab"),
  tabGoto: { group: "tabs", keys: ["T", "1…9"], description: "Go to a tab (9: the last one)", leader: { key: "1…9", action: { kind: "goto", n: 1 } } },
  tabNext: leader("]", { kind: "cycle", delta: 1 }, "Next tab"),
  tabPrev: leader("[", { kind: "cycle", delta: -1 }, "Previous tab"),
  tabPick: leader("t", { kind: "pick" }, "Go to tab… (also in the command palette)"),
  // Panes side by side (lib/panes.ts).
  tabSplit: leader("s", { kind: "split" }, "Open the tab to the side (split)"),
  paneLeft: { group: "tabs", keys: ["T", "←"], description: "Focus the pane on the left", leader: { key: "ArrowLeft", action: { kind: "focus", delta: -1 } } },
  paneRight: { group: "tabs", keys: ["T", "→"], description: "Focus the pane on the right", leader: { key: "ArrowRight", action: { kind: "focus", delta: 1 } } },
  tabMoveLeft: { group: "tabs", keys: ["T", "Shift", "←"], description: "Move the tab to the pane on the left (a new one if none)", leader: { key: "Shift+ArrowLeft", action: { kind: "move", delta: -1 } } },
  tabMoveRight: { group: "tabs", keys: ["T", "Shift", "→"], description: "Move the tab to the pane on the right (a new one if none)", leader: { key: "Shift+ArrowRight", action: { kind: "move", delta: 1 } } },
  openToSide: { group: "tabs", keys: ["Alt", "click"], description: "Open a link or a sidebar item to the side" },
  // The installed app's own keys (components/tabs/useTabShortcuts.ts).
  appTabNew: { group: "tabs", keys: ["Mod", "T"], description: "New tab", only: "installed", chord: "mod+KeyT" },
  appTabClose: { group: "tabs", keys: ["Mod", "W"], description: "Close the tab", only: "installed", chord: "mod+KeyW" },
  appTabReopen: { group: "tabs", keys: ["Mod", "Shift", "T"], description: "Reopen the last closed tab", only: "installed", chord: "mod+shift+KeyT" },
  appTabGoto: { group: "tabs", keys: ["Mod", "1…9"], description: "Go to a tab", only: "installed", chord: "mod+Digit" },
  appTabNext: { group: "tabs", keys: ["Ctrl", "Tab"], description: "Next tab", only: "installed", chord: "ctrl+Tab" },
  appTabPrev: { group: "tabs", keys: ["Ctrl", "Shift", "Tab"], description: "Previous tab", only: "installed", chord: "ctrl+shift+Tab" },
  openInTab: { group: "tabs", keys: ["Mod", "click", "or", "middle click"], description: "Open a link, a sidebar item or a ⌘K hit in a background tab" },
  closeTabClick: { group: "tabs", keys: ["middle click"], description: "Close a tab (on the tab bar)" },
  tabBarNew: { group: "tabs", keys: ["double click"], description: "New tab (on the tab bar's empty space)" },
  tabBarKeys: { group: "tabs", keys: ["←", "→", "or", "Home", "End"], description: "Move along the tab bar; Delete closes the tab" },

  // The command palette (components/CommandPalette.tsx).
  paletteMove: { group: "palette", keys: ["↑", "↓"], description: "Move through the results" },
  paletteOpen: { group: "palette", keys: ["Enter"], description: "Open the highlighted result" },
  paletteJump: { group: "palette", keys: ["0…9"], description: "Open that numbered row (before you type)" },
  paletteAsk: { group: "palette", keys: ["Tab"], description: "Ask IQ the question you typed" },

  // The message composer (components/Composer.tsx).
  send: { group: "composer", keys: ["Enter"], description: "Send the message (while a reply streams, add it to the turn)" },
  newline: { group: "composer", keys: ["Shift", "Enter", "or", "Alt", "Enter"], description: "Insert a newline" },
  recall: { group: "composer", keys: ["↑", "↓"], description: "Recall earlier messages" },
  stop: { group: "composer", keys: ["Esc"], description: "Stop the reply that is streaming" },
  slashPick: { group: "composer", keys: ["/", "then", "Tab", "or", "Enter"], description: "Pick a slash command (Esc clears it)" },

  // Text and Markdown fields (lib/useMarkdownEditor.ts, forms).
  bold: { group: "text", keys: ["Mod", "B"], description: "Bold", matches: mod("b") },
  italic: { group: "text", keys: ["Mod", "I"], description: "Italic", matches: mod("i") },
  link: { group: "text", keys: ["Mod", "K"], description: "Link (in a Markdown field)", matches: mod("k") },
  code: { group: "text", keys: ["Mod", "E"], description: "Inline code", matches: mod("e") },
  strike: { group: "text", keys: ["Mod", "Shift", "X"], description: "Strikethrough", matches: mod("x", true) },
  submit: {
    group: "text",
    keys: ["Mod", "Enter"],
    description: "Submit the form: a new topic, a commit message, an edited reply, a workflow brief",
    matches: (e) => e.key === "Enter" && (e.metaKey || e.ctrlKey),
  },
  cancelEdit: { group: "text", keys: ["Esc"], description: "Cancel an inline edit (a title, a reply)" },

  // Files and editors (lib/useSaveShortcut.ts, the step and plain-text editors).
  save: { group: "files", keys: ["Mod", "S"], description: "Save the open file or document", matches: mod("s") },
  zoom: { group: "files", keys: ["+", "−", "0"], description: "Zoom in, out or reset an image or text preview (also Mod + wheel)" },

  // Lists (the conversation timeline rail, sidebar rows).
  listMove: { group: "lists", keys: ["↑", "↓", "or", "Home", "End"], description: "Move through the timeline rail" },
  listOpen: { group: "lists", keys: ["Enter", "or", "Space"], description: "Open the focused row" },
} satisfies Record<string, Shortcut>;

export type ShortcutId = keyof typeof SHORTCUTS;

/** The first core shortcut whose key press `e` is, or null (shortcuts with a matcher only). */
export function coreShortcutFor(e: KeyLike): ShortcutId | null {
  const hit = (Object.entries(SHORTCUTS) as [ShortcutId, Shortcut][]).find(([, s]) => s.matches?.(e));
  return hit?.[0] ?? null;
}

/** Whether `e` is that shortcut's key press. */
export function matchesShortcut(id: ShortcutId, e: KeyLike): boolean {
  const s: Shortcut = SHORTCUTS[id];
  return s.matches?.(e) ?? false;
}

export const IS_MAC = typeof navigator !== "undefined" && /mac|iphone|ipad/i.test(navigator.platform);

/** Running as an installed app (PWA): the window, not the browser, owns ⌘T and friends. */
export function isInstalledApp(): boolean {
  if (typeof window === "undefined") return false;
  return ["standalone", "window-controls-overlay", "minimal-ui"].some(
    (mode) => window.matchMedia?.(`(display-mode: ${mode})`).matches,
  );
}

/** This window's context, for the help. */
export function currentShortcutContext(): ShortcutContext {
  return { mac: IS_MAC, installed: isInstalledApp() };
}

const GROUP_TITLES: Record<ShortcutGroupId, string> = {
  anywhere: "Anywhere",
  tabs: "Tabs",
  palette: "Command palette",
  composer: "Composer",
  text: "Text and Markdown fields",
  files: "Files and editors",
  lists: "Lists",
};

/** One key cap as shown on this platform; "or" stays a separator. */
export function keyCap(key: string, mac: boolean): string {
  const caps: Record<string, [string, string]> = { Mod: ["⌘", "Ctrl"], Shift: ["⇧", "Shift"], Ctrl: ["⌃", "Ctrl"], Alt: ["⌥", "Alt"] };
  return caps[key]?.[mac ? 0 : 1] ?? key;
}

/** One line of the help; a plugin's has its own id (`Id` = string). */
export interface ShortcutEntry<Id extends string = ShortcutId> {
  id: Id;
  /** One key cap per element; "or" and "then" are separators. */
  keys: string[];
  description: string;
}

export interface ShortcutGroup<Id extends string = ShortcutId> {
  title: string;
  entries: ShortcutEntry<Id>[];
}

/** The help's groups for a context: the shortcuts that apply there, with this platform's key caps. */
export function shortcutGroups(ctx: ShortcutContext): ShortcutGroup[] {
  const where = ctx.installed ? "installed" : "browser";
  return (Object.keys(GROUP_TITLES) as ShortcutGroupId[]).map((group) => ({
    title: GROUP_TITLES[group],
    entries: (Object.entries(SHORTCUTS) as [ShortcutId, Shortcut][])
      .filter(([, s]) => s.group === group && (!s.only || s.only === where))
      .map(([id, s]) => ({ id, keys: s.keys.map((k) => keyCap(k, ctx.mac)), description: s.description })),
  }));
}

/** The registry's shortcuts that have a given field, by id (the handlers' tables). */
export function shortcutsWith<F extends "chord" | "leader">(field: F): [ShortcutId, Required<Pick<Shortcut, F>>[F]][] {
  return (Object.entries(SHORTCUTS) as [ShortcutId, Shortcut][]).flatMap(([id, s]) => (s[field] ? [[id, s[field]!]] : []));
}

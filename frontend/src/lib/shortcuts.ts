export interface ShortcutEntry {
  /** One key cap per element; rendered as separate `<kbd>`s. */
  keys: string[];
  description: string;
}

export interface ShortcutGroup {
  title: string;
  entries: ShortcutEntry[];
}

export const IS_MAC =
  typeof navigator !== "undefined" && /mac|iphone|ipad/i.test(navigator.platform);

const MOD = IS_MAC ? "⌘" : "Ctrl";
const SHIFT = IS_MAC ? "⇧" : "Shift";
const CTRL = IS_MAC ? "⌃" : "Ctrl";

// Source of truth for the "Keyboard shortcuts" dialog. The handlers live in
// useGlobalShortcuts.ts, components/tabs/useTabShortcuts.ts and Composer.tsx;
// keep this list in step with them.
export const SHORTCUT_GROUPS: ShortcutGroup[] = [
  {
    title: "Anywhere",
    entries: [
      { keys: [MOD, "K"], description: "Open the command palette" },
      { keys: ["/"], description: "Open the command palette (when not typing)" },
      { keys: [MOD, SHIFT, "K"], description: "Ask IQ, using the selected text" },
      { keys: ["C"], description: "Focus the message composer (when not typing)" },
      { keys: ["N"], description: "Start a new item in the current section (when not typing)" },
      { keys: ["?"], description: "Show this list (when not typing)" },
      { keys: ["Esc"], description: "Close the open dialog or menu" },
    ],
  },
  // `t` then a key, outside text fields: everywhere, in a browser tab too.
  {
    title: "Tabs",
    entries: [
      { keys: ["T", "N"], description: "New tab" },
      { keys: ["T", "W"], description: "Close the tab" },
      { keys: ["T", "U"], description: "Reopen the last closed tab" },
      { keys: ["T", "1…9"], description: "Go to a tab (9: the last one)" },
      { keys: ["T", "]", "·", "T", "["], description: "Next / previous tab" },
      { keys: ["T", "T"], description: "Go to tab… (also in the command palette)" },
      { keys: [MOD, "click"], description: "Open in a background tab (or middle click)" },
    ],
  },
  // The browser keeps these for its own tabs; they reach Precursor installed as an app.
  {
    title: "Tabs (installed app)",
    entries: [
      { keys: [MOD, "T"], description: "New tab" },
      { keys: [MOD, "W"], description: "Close the tab" },
      { keys: [MOD, SHIFT, "T"], description: "Reopen the last closed tab" },
      { keys: [MOD, "1…9"], description: "Go to a tab" },
      { keys: [CTRL, "Tab", "·", CTRL, SHIFT, "Tab"], description: "Next / previous tab" },
    ],
  },
  {
    title: "Composer",
    entries: [
      { keys: ["Enter"], description: "Send the message" },
      { keys: ["Shift", "Enter"], description: "Insert a newline" },
      { keys: ["↑", "↓"], description: "Recall earlier messages" },
      { keys: ["Esc"], description: "Stop the reply that is streaming" },
    ],
  },
];

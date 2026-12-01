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
const ALT = IS_MAC ? "⌥" : "Alt";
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
  {
    // The browser keeps the ⌘ keys for its own tabs; they reach Precursor when
    // it is installed as an app. The ⌥ keys work everywhere, outside text fields.
    title: "Tabs (installed app · in a browser)",
    entries: [
      { keys: [MOD, "T", "·", ALT, "T"], description: "New tab" },
      { keys: [MOD, "W", "·", ALT, "W"], description: "Close the tab" },
      { keys: [MOD, SHIFT, "T", "·", ALT, SHIFT, "T"], description: "Reopen the last closed tab" },
      { keys: [MOD, "1…9", "·", ALT, "1…9"], description: "Go to a tab (9: the last one)" },
      { keys: [CTRL, "Tab", "·", ALT, "]"], description: "Next tab" },
      { keys: [CTRL, SHIFT, "Tab", "·", ALT, "["], description: "Previous tab" },
      { keys: [MOD, "click"], description: "Open a link in a background tab (or middle click)" },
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

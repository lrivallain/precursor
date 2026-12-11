// Global shortcuts as text ("alt+shift+space"), as precursor/backend/quick/
// shortcut.py reads them: recorded from a key press and written the OS's way.

export const MODIFIERS = ["ctrl", "alt", "shift", "cmd"] as const;
export type Modifier = (typeof MODIFIERS)[number];

const MAC_SYMBOLS: Record<Modifier, string> = { ctrl: "⌃", alt: "⌥", shift: "⇧", cmd: "⌘" };
const PC_NAMES: Record<Modifier, string> = { ctrl: "Ctrl", alt: "Alt", shift: "Shift", cmd: "Win" };

export interface KeyLike {
  code: string;
  ctrlKey: boolean;
  altKey: boolean;
  shiftKey: boolean;
  metaKey: boolean;
}

/**
 * The key of a press as the backend names it, from its physical position
 * (`code`), so ⌥ on a Mac (which changes `key`) still reads as the letter.
 * Null for keys a global shortcut can't use (modifiers alone, punctuation...).
 */
export function keyName(code: string): string | null {
  const letter = /^Key([A-Z])$/.exec(code);
  if (letter) return letter[1].toLowerCase();
  const digit = /^Digit([0-9])$/.exec(code);
  if (digit) return digit[1];
  if (code === "Space") return "space";
  const fn = /^F([1-9]|1[0-2])$/.exec(code);
  return fn ? `f${fn[1]}` : null;
}

export type Recorded = { spec: string } | { problem: string } | null;

/**
 * What a key press in the shortcut field records: a spec, a reason it can't be
 * used, or null while only modifiers are held.
 */
export function recordShortcut(e: KeyLike): Recorded {
  if (/^(Shift|Control|Alt|Meta|OS)(Left|Right)?$/.test(e.code)) return null;
  const key = keyName(e.code);
  if (!key) return { problem: "Use a letter, a digit, Space or F1-F12 as the key." };
  const held: Record<Modifier, boolean> = { ctrl: e.ctrlKey, alt: e.altKey, shift: e.shiftKey, cmd: e.metaKey };
  const mods = MODIFIERS.filter((m) => held[m]);
  if (!mods.some((m) => m !== "shift")) return { problem: "Hold Ctrl, Alt or ⌘/Win with the key." };
  return { spec: [...mods, key].join("+") };
}

/** "alt+shift+space" as the OS writes it: "⌥⇧Space" on macOS, "Alt+Shift+Space" elsewhere. */
export function shortcutLabel(spec: string, mac: boolean): string {
  const parts = spec.split("+");
  const key = parts.pop() ?? "";
  const shownKey = key.length > 1 ? key[0].toUpperCase() + key.slice(1) : key.toUpperCase();
  const mods = MODIFIERS.filter((m) => parts.includes(m));
  if (mac) return mods.map((m) => MAC_SYMBOLS[m]).join("") + shownKey;
  return [...mods.map((m) => PC_NAMES[m]), shownKey].join("+");
}

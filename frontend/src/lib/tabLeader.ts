// The `t` leader sequence for tabs: `t` then one key, outside text fields, the
// same on every platform, in a browser tab and in the installed app. A browser
// keeps ⌘/Ctrl+T, W, Tab and 1…9 for itself, so these are the tab keys that
// always work. Pure: components/tabs/useTabShortcuts.ts feeds it key presses.

import { SHORTCUTS, shortcutsWith, type LeaderAction } from "./shortcuts";

export type { LeaderAction };

/** How long after `t` the next key still counts. */
export const LEADER_TIMEOUT_MS = 1500;

/** The keys that may follow `t`, for the hint (from the shortcut registry). */
const KEY_CAPS: Record<string, string> = { ArrowLeft: "←", ArrowRight: "→", "Shift+ArrowLeft": "⇧←", "Shift+ArrowRight": "⇧→" };

export const LEADER_KEYS: { keys: string; label: string }[] = shortcutsWith("leader").map(([id, l]) => ({
  keys: KEY_CAPS[l.key] ?? l.key,
  label: SHORTCUTS[id].description.replace(/ \(.*\)$/, ""),
}));

/** The parts of a key press the sequence reads. */
export interface LeaderKey {
  key: string;
  code: string;
  metaKey: boolean;
  ctrlKey: boolean;
  altKey: boolean;
  shiftKey: boolean;
}

export type LeaderStep =
  /** Not ours: let the key through. */
  | { type: "pass" }
  /** `t`: wait for the next key. */
  | { type: "arm" }
  /** The sequence is over without an action (Escape, a timeout); the key is not ours. */
  | { type: "cancel"; consume: boolean }
  | { type: "action"; action: LeaderAction };

// The letters after `t`, from the registry; digits are read apart.
const LETTERS: Record<string, LeaderAction> = Object.fromEntries(
  shortcutsWith("leader").flatMap(([, l]) => (l.action.kind === "goto" ? [] : [[l.key, l.action]])),
);

const MODIFIER_KEYS = new Set(["Shift", "Control", "Alt", "AltGraph", "Meta", "CapsLock", "OS"]);

/**
 * The action for the key after `t`, or null. The character typed wins, so `[`
 * typed as ⌥⇧5 (French Mac) or AltGr+8 (QWERTZ) is `[`; only a character the
 * table doesn't know falls back to the digit key under it (AZERTY types
 * digits with Shift).
 */
export function leaderAction(k: LeaderKey): LeaderAction | null {
  // ⌘ or Ctrl alone is a browser or app chord; Ctrl+Alt is AltGr, which some layouts need for [ and ].
  if (k.metaKey || (k.ctrlKey && !k.altKey)) return null;
  if (/^[1-9]$/.test(k.key)) return { kind: "goto", n: Number(k.key) };
  // ⇧ only counts on the arrows (`t ⇧←` moves the tab); elsewhere the character says it.
  const shifted = k.shiftKey && k.key.startsWith("Arrow") ? "Shift+" : "";
  const letter = LETTERS[shifted + leaderChar(k)];
  if (letter) return letter;
  const digit = /^Digit([1-9])$/.exec(k.code)?.[1];
  return digit ? { kind: "goto", n: Number(digit) } : null;
}

const CODE_CHARS: Record<string, string> = { BracketLeft: "[", BracketRight: "]" };

/**
 * The character a key stands for: the one typed when it is ASCII (AZERTY,
 * QWERTZ, a French Mac's ⌥⇧5 for `[`), else the Latin one under it, so `t n`
 * works on a Cyrillic or Greek layout too.
 */
export function leaderChar(k: Pick<LeaderKey, "key" | "code">): string {
  if (/^[\x21-\x7e]$/.test(k.key)) return k.key.toLowerCase();
  const letter = /^Key([A-Z])$/.exec(k.code)?.[1];
  return letter ? letter.toLowerCase() : (CODE_CHARS[k.code] ?? k.key);
}

function isLeader(k: LeaderKey): boolean {
  return leaderChar(k) === "t" && !k.metaKey && !k.ctrlKey && !k.altKey && !k.shiftKey;
}

/**
 * One key press: `armedAt` is when `t` was pressed (null when not armed).
 * Typing targets and open dialogs are the caller's to rule out first.
 */
export function leaderStep(armedAt: number | null, k: LeaderKey, now: number): LeaderStep {
  const armed = armedAt != null && now - armedAt <= LEADER_TIMEOUT_MS;
  if (!armed) return isLeader(k) ? { type: "arm" } : armedAt != null ? { type: "cancel", consume: false } : { type: "pass" };
  // Holding Shift (or AltGr) for the next key is not the next key.
  if (MODIFIER_KEYS.has(k.key)) return { type: "pass" };
  if (k.key === "Escape") return { type: "cancel", consume: true };
  const action = leaderAction(k);
  return action ? { type: "action", action } : { type: "cancel", consume: false };
}

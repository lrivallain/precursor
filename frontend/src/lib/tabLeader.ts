// The `t` leader sequence for tabs: `t` then one key, outside text fields, the
// same on every platform, in a browser tab and in the installed app. A browser
// keeps ⌘/Ctrl+T, W, Tab and 1…9 for itself, so these are the tab keys that
// always work. Pure: components/tabs/useTabShortcuts.ts feeds it key presses.

export type LeaderAction =
  | { kind: "new" }
  | { kind: "close" }
  | { kind: "reopen" }
  | { kind: "goto"; n: number }
  | { kind: "cycle"; delta: 1 | -1 }
  | { kind: "pick" };

/** How long after `t` the next key still counts. */
export const LEADER_TIMEOUT_MS = 1500;

/** The keys that may follow `t`, for the hint and the help. */
export const LEADER_KEYS: { keys: string; label: string }[] = [
  { keys: "n", label: "New tab" },
  { keys: "w", label: "Close tab" },
  { keys: "u", label: "Reopen closed tab" },
  { keys: "1…9", label: "Go to tab" },
  { keys: "] [", label: "Next / previous tab" },
  { keys: "t", label: "Go to tab…" },
];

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

const LETTERS: Record<string, LeaderAction> = {
  n: { kind: "new" },
  w: { kind: "close" },
  u: { kind: "reopen" },
  t: { kind: "pick" },
  "]": { kind: "cycle", delta: 1 },
  "[": { kind: "cycle", delta: -1 },
};

const MODIFIER_KEYS = new Set(["Shift", "Control", "Alt", "AltGraph", "Meta", "CapsLock", "OS"]);

/** The action for the key after `t`, or null. Digits read from `code` too (AZERTY types them with Shift). */
export function leaderAction(k: LeaderKey): LeaderAction | null {
  // ⌘ or Ctrl alone is a browser or app chord; Ctrl+Alt is AltGr, which some layouts need for [ and ].
  if (k.metaKey || (k.ctrlKey && !k.altKey)) return null;
  const digit = /^[1-9]$/.exec(k.key)?.[0] ?? /^Digit([1-9])$/.exec(k.code)?.[1];
  if (digit) return { kind: "goto", n: Number(digit) };
  return LETTERS[k.key.toLowerCase()] ?? null;
}

function isLeader(k: LeaderKey): boolean {
  return k.key === "t" && !k.metaKey && !k.ctrlKey && !k.altKey && !k.shiftKey;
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

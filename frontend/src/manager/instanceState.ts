// What each instance can do in its state, and why not when it can't.
import { instanceColor } from "../lib/instanceIdentity";
import type { InstanceRow } from "./bridge";

export const STATE_LABEL = {
  running: "Running",
  stopped: "Stopped",
  error: "Settings unreadable",
  busy: "Working…",
} as const;

export type ShownState = keyof typeof STATE_LABEL;

export function shownState(row: InstanceRow, busy: boolean): ShownState {
  return busy ? "busy" : row.state;
}

/** The logo's tint: none for `default`, which keeps the Precursor logo. */
export function logoColor(row: Pick<InstanceRow, "name" | "color" | "is_default">): string | null {
  return row.is_default ? null : instanceColor(row.name, row.color);
}

/** Why it can't be renamed now, or "" when it can. */
export function renameBlocker(row: InstanceRow, busy: boolean): string {
  if (row.is_default) return "“default” can’t be renamed";
  if (busy) return "Wait for it to finish";
  if (row.state === "running") return "Stop it to rename it";
  return "";
}

/** Why it can't be removed now, or "" when it can. */
export function removeBlocker(row: InstanceRow, busy: boolean): string {
  if (row.is_default) return "The default instance can’t be removed.";
  if (busy) return "Wait for it to finish.";
  if (row.state === "running") return "Stop it to remove it.";
  return "";
}

/**
 * The colour to save before renaming `row`, or null: an uncoloured instance
 * shows a colour derived from its name, which a rename would change.
 */
export function colourToPin(row: Pick<InstanceRow, "name" | "color" | "is_default">): string | null {
  return row.is_default || row.color ? null : instanceColor(row.name, "");
}

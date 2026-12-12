// Which dialog is open. "Remove" is bound to the instance it was opened for,
// by name: a change of selection never retargets it.
import type { InstanceRow } from "./bridge";

export type SheetState =
  | { kind: "add" }
  | { kind: "quick" }
  | { kind: "updates" }
  | { kind: "remove"; name: string }
  | null;

/** The row the Remove dialog is about, or null (no such dialog, or the row is gone). */
export function removeTarget(sheet: SheetState, rows: readonly InstanceRow[]): InstanceRow | null {
  if (sheet?.kind !== "remove") return null;
  return rows.find((r) => r.name === sheet.name) ?? null;
}

/** `sheet`, or null once the instance its Remove dialog was opened for has gone. */
export function liveSheet(sheet: SheetState, rows: readonly InstanceRow[] | null): SheetState {
  if (sheet?.kind !== "remove" || rows === null) return sheet;
  return removeTarget(sheet, rows) ? sheet : null;
}

/** Whether the quick prompt's dialog is the one open. */
export function quickPromptOpen(sheet: SheetState): boolean {
  return sheet?.kind === "quick";
}

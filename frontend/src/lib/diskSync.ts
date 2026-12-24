import { parseToolMeta } from "./toolMeta";
import type { Message } from "./types";

/**
 * What to do with the open file once its text on disk is known:
 * - `none`: the disk still holds what was last loaded or saved;
 * - `reload`: it changed and nothing is unsaved, so show the new text;
 * - `adopt`: it changed to exactly the unsaved text, which is now saved;
 * - `conflict`: it changed and unsaved edits differ, so keep them and say so.
 */
export type DiskChange = "none" | "reload" | "adopt" | "conflict";

export function diskChange(disk: string, saved: string, buffer: string): DiskChange {
  if (disk === saved) return "none";
  if (buffer === saved) return "reload";
  return disk === buffer ? "adopt" : "conflict";
}

/** A conversation's live state, as far as its turns can change files. */
export interface TurnActivity {
  streaming: boolean;
  /** Tool calls that have returned: each one may have written a file. */
  settledTools: number;
}

export function turnActivity(streaming: boolean, messages: readonly Message[]): TurnActivity {
  let settledTools = 0;
  for (const m of messages) {
    if (m.role === "tool" && parseToolMeta(m.tool_calls)?.pending === false) settledTools++;
  }
  return { streaming, settledTools };
}

/** A tool call returned, or the turn ended: files may have changed since `before`. */
export function filesMayHaveChanged(before: TurnActivity, after: TurnActivity): boolean {
  return after.settledTools > before.settledTools || (before.streaming && !after.streaming);
}

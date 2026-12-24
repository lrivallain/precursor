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

/** The open file as a check sees it. */
export interface FileState {
  path: string | null;
  content: string;
  savedContent: string;
  /** A load or save is under way. */
  busy: boolean;
}

/**
 * What a disk read started at `started` means once it returns at `now`:
 * `drop` when another file is open; `retry` when a load or save ran meanwhile,
 * whose result this read may predate (check again once the file is idle).
 */
export function settleCheck(
  started: Pick<FileState, "path" | "savedContent">,
  now: FileState,
  disk: string,
): DiskChange | "drop" | "retry" {
  if (now.path !== started.path) return "drop";
  if (now.busy || now.savedContent !== started.savedContent) return "retry";
  return diskChange(disk, now.savedContent, now.content);
}

/** A conversation's live state, as far as its turns can change files. */
export interface TurnActivity {
  streaming: boolean;
  /** Tool calls that have returned: each one may have written a file. */
  settledTools: number;
}

// The stream store replaces a row when it changes and keeps the others, so a
// row's answer holds for its lifetime: no re-parsing (a write's arguments carry
// the whole file) on every streamed token.
const settledRows = new WeakMap<Message, boolean>();

function isSettledTool(m: Message): boolean {
  if (m.role !== "tool") return false;
  let settled = settledRows.get(m);
  if (settled === undefined) {
    settled = parseToolMeta(m.tool_calls)?.pending === false;
    settledRows.set(m, settled);
  }
  return settled;
}

export function turnActivity(streaming: boolean, messages: readonly Message[]): TurnActivity {
  let settledTools = 0;
  for (const m of messages) if (isSettledTool(m)) settledTools++;
  return { streaming, settledTools };
}

/** A tool call returned, or the turn ended: files may have changed since `before`. */
export function filesMayHaveChanged(before: TurnActivity, after: TurnActivity): boolean {
  return after.settledTools > before.settledTools || (before.streaming && !after.streaming);
}

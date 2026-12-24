import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { diskChange, filesMayHaveChanged, turnActivity } from "./diskSync";
import { streamStore } from "./streamStore";
import { isEditable } from "./workspaceFileTypes";

function activityOf(key: string) {
  return turnActivity(streamStore.isStreaming(key), streamStore.bufferedMessages(key));
}

/**
 * Calls `onChange` each time a turn of the conversation `key` (a `convKey`)
 * may have changed files: a tool call returned, or the turn ended (also one
 * running in another window).
 */
export function useTurnFileActivity(key: string | null, onChange: () => void): void {
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;
  useEffect(() => {
    if (!key) return;
    let last = activityOf(key);
    return streamStore.subscribe(() => {
      const next = activityOf(key);
      if (filesMayHaveChanged(last, next)) onChangeRef.current();
      last = next;
    });
  }, [key]);
}

interface OpenFile {
  workspaceId: number;
  path: string | null;
  /** The editor's text, and the text last loaded from or saved to disk. */
  content: string;
  savedContent: string;
  /** A load or save is under way: its own result wins. */
  busy: boolean;
  /** Show `text`, now the file's text on disk. */
  onReload: (text: string) => void;
}

/**
 * Follows the open file on disk when something else writes it. `check()`
 * re-reads it: a file without unsaved edits shows the new text, one with
 * unsaved edits keeps them and `changedOnDisk` says the disk moved on.
 */
export function useOpenFileSync(file: OpenFile): { changedOnDisk: boolean; check: () => Promise<void> } {
  const latest = useRef(file);
  latest.current = file;
  const checkId = useRef(0);
  // The file whose disk text moved on, and the saved text it moved on from.
  const [changed, setChanged] = useState<{ path: string; saved: string } | null>(null);
  const { workspaceId } = file;

  const check = useCallback(async () => {
    const path = latest.current.path;
    if (!path || !isEditable(path)) return;
    const id = ++checkId.current;
    let disk: string;
    try {
      disk = (await api.workspaces.readFile(workspaceId, path)).content;
    } catch {
      return; // gone or unreadable: the tree refresh shows what happened
    }
    const now = latest.current;
    if (id !== checkId.current || now.path !== path || now.busy) return;
    const change = diskChange(disk, now.savedContent, now.content);
    if (change === "conflict") {
      setChanged({ path, saved: now.savedContent });
    } else if (change !== "none") {
      setChanged(null);
      now.onReload(disk);
    }
  }, [workspaceId]);

  // A save or a reload settles it (the saved text moves on); undoing the edits
  // only hides it while nothing is unsaved.
  const changedOnDisk =
    changed !== null &&
    changed.path === file.path &&
    changed.saved === file.savedContent &&
    file.content !== file.savedContent;
  return { changedOnDisk, check };
}

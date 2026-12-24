import { useCallback, useEffect, useRef, useState } from "react";
import { api } from "./api";
import { filesMayHaveChanged, settleCheck, turnActivity } from "./diskSync";
import { streamStore } from "./streamStore";
import { isEditable } from "./workspaceFileTypes";

function activityOf(key: string) {
  return turnActivity(streamStore.isStreaming(key), streamStore.bufferedMessages(key));
}

/**
 * Calls `onChange` each time a turn of the conversation `key` (a `convKey`)
 * may have changed files: a tool call returned, or the turn ended (also one
 * running in another window). `turnEnded` tells the two apart.
 */
export function useTurnFileActivity(
  key: string | null,
  onChange: (turnEnded: boolean) => void,
): void {
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;
  useEffect(() => {
    if (!key) return;
    let last = activityOf(key);
    return streamStore.subscribe(() => {
      const next = activityOf(key);
      if (filesMayHaveChanged(last, next)) onChangeRef.current(last.streaming && !next.streaming);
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
  /** Show `text`, now the file's text on disk, in place of the editor's `from`. */
  onReload: (text: string, from: string) => void;
  /** A file shown from disk (image, PDF) may have changed: show it again. */
  onMediaChanged: () => void;
}

/**
 * Follows the open file on disk when something else writes it. `check()`
 * re-reads it: a file without unsaved edits shows the new text, one with
 * unsaved edits keeps them and `changedOnDisk` says the disk moved on.
 */
export function useOpenFileSync(file: OpenFile): {
  changedOnDisk: boolean;
  check: (turnEnded: boolean) => Promise<void>;
} {
  const latest = useRef(file);
  latest.current = file;
  const checkId = useRef(0);
  // The file whose disk text moved on, and the saved text it moved on from.
  const [changed, setChanged] = useState<{ path: string; saved: string } | null>(null);
  const [retry, setRetry] = useState(false);
  const { workspaceId } = file;

  const check = useCallback(
    async (turnEnded: boolean) => {
      const { path, savedContent } = latest.current;
      if (!path) return;
      if (!isEditable(path)) {
        // No text to compare: refresh once the turn is over, not on every call.
        if (turnEnded) latest.current.onMediaChanged();
        return;
      }
      const id = ++checkId.current;
      let disk: string;
      try {
        disk = (await api.workspaces.readFile(workspaceId, path)).content;
      } catch {
        return; // gone or unreadable: the tree refresh shows what happened
      }
      if (id !== checkId.current) return; // a newer check reads it again
      const now = latest.current;
      const change = settleCheck({ path, savedContent }, now, disk);
      if (change === "drop") return;
      if (change === "retry") {
        setRetry(true);
        return;
      }
      if (change === "conflict") {
        setChanged({ path, saved: now.savedContent });
        return;
      }
      setChanged((c) => (c?.path === path ? null : c));
      if (change !== "none") now.onReload(disk, now.content);
    },
    [workspaceId],
  );

  // A check that met a load or save reads the file again once it is idle.
  useEffect(() => {
    if (!retry || file.busy) return;
    setRetry(false);
    void check(false);
  }, [retry, file.busy, check]);

  // A save or a reload settles it (the saved text moves on); undoing the edits
  // only hides it while nothing is unsaved.
  const changedOnDisk =
    changed !== null &&
    changed.path === file.path &&
    changed.saved === file.savedContent &&
    file.content !== file.savedContent;
  return { changedOnDisk, check };
}

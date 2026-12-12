import { useEffect, useRef, useState } from "react";
import { call } from "../lib/apiClient";
import type { Workspace } from "../lib/types";

/**
 * Opt an attached folder in to the folder backup (Settings → Backup). Off by
 * default: Precursor doesn't own that tree, which may be large or hold secrets.
 */
export function WorkspaceBackupToggle({ workspace }: { workspace: Workspace }) {
  const [checked, setChecked] = useState(workspace.backup_enabled);
  const [failed, setFailed] = useState(false);
  // Bumped when the user edits, so a read that started earlier can't overwrite it.
  const edits = useRef(0);

  // The workspace list isn't refreshed after a change made here, so read the
  // saved value when the workspace is opened.
  useEffect(() => {
    let live = true;
    const seen = edits.current;
    void call("GET /api/workspaces")
      .then((list) => {
        const fresh = list.find((w) => w.id === workspace.id);
        if (live && fresh && edits.current === seen) setChecked(fresh.backup_enabled);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [workspace.id]);

  async function change(next: boolean): Promise<void> {
    edits.current += 1;
    setFailed(false);
    setChecked(next);
    try {
      await call("PATCH /api/workspaces/{workspace_id}", {
        path: { workspace_id: workspace.id },
        body: { backup_enabled: next },
      });
    } catch {
      setChecked(!next);
      setFailed(true);
    }
  }

  return (
    <label
      className="flex items-center gap-1.5 text-xs text-muted cursor-pointer"
      data-tooltip="Zip this folder into the folder backup (Settings → Backup). Everything in it is copied, secrets such as .env files or keys included, unless a .gitignore excludes it; files over the size limit are skipped."
    >
      <input
        type="checkbox"
        checked={checked}
        onChange={(e) => void change(e.target.checked)}
        className="accent-accent"
      />
      Include in backups
      {failed && <span className="text-red-500">Not saved</span>}
    </label>
  );
}

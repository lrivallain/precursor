import { useEffect, useState } from "react";
import { api } from "../lib/api";
import type { Workspace } from "../lib/types";

/**
 * Opt an attached folder in to the folder backup (Settings → Backup). Off by
 * default: Precursor doesn't own that tree, which may be large or hold secrets.
 */
export function WorkspaceBackupToggle({
  workspace,
  onError,
}: {
  workspace: Workspace;
  onError: (msg: string | null) => void;
}) {
  const [checked, setChecked] = useState(workspace.backup_enabled);

  // The workspace list isn't refreshed after a change made here, so read the
  // saved value when the workspace is opened.
  useEffect(() => {
    let live = true;
    void api.workspaces
      .list()
      .then((list) => {
        const fresh = list.find((w) => w.id === workspace.id);
        if (live && fresh) setChecked(fresh.backup_enabled);
      })
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [workspace.id]);

  async function change(next: boolean): Promise<void> {
    onError(null);
    setChecked(next);
    try {
      await api.workspaces.update(workspace.id, { backup_enabled: next });
    } catch (e) {
      setChecked(!next);
      onError(e instanceof Error ? e.message : String(e));
    }
  }

  return (
    <label
      className="flex items-center gap-1.5 text-xs text-muted cursor-pointer"
      data-tooltip="Include this folder in the folder backup (Settings → Backup): files over the size limit and .gitignore matches are skipped"
    >
      <input
        type="checkbox"
        checked={checked}
        onChange={(e) => void change(e.target.checked)}
        className="accent-accent"
      />
      Include in backups
    </label>
  );
}

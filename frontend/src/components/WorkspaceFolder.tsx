import { useState } from "react";
import { ClipboardCheck, ClipboardCopy, FolderInput, Loader2, TriangleAlert } from "lucide-react";
import { call } from "../lib/apiClient";
import type { Workspace } from "../lib/types";
import { useBusyAction } from "../lib/useBusyAction";
import { workspaceChanges } from "../lib/workspaceChanges";
import { clearResolvedPaths } from "../lib/workspaceRedirects";
import { Modal } from "./Modal";
import { OpenInVSCode } from "./OpenInVSCode";
import { useCopyLocalPath } from "./useCopyLocalPath";
import { workspaceAbsolutePath } from "../lib/localPath";

const ICON_BUTTON = "p-1 rounded hover:bg-surface text-muted hover:text-text";

// The folder the user attached: inside a git repository, `path` is the
// repository's root and `subdir` the folder within it.
function attachedFolder(workspace: Workspace): string {
  return workspace.path ? workspaceAbsolutePath(workspace.path, workspace.subdir) : "";
}

/** Point an attached workspace at the folder's new place; its links keep working. */
function ChangeFolderDialog({ workspace, onClose }: { workspace: Workspace; onClose: () => void }) {
  const [path, setPath] = useState(() => attachedFolder(workspace));
  const { busy, error, run } = useBusyAction();

  async function save(): Promise<void> {
    const done = await run(() =>
      call("POST /api/workspaces/{workspace_id}/relocate", {
        path: { workspace_id: workspace.id },
        body: { path: path.trim() },
      }),
    );
    if (!done) return;
    onClose();
    // A canvas or link read while the folder was missing resolves again.
    clearResolvedPaths();
    workspaceChanges.emit();
  }

  return (
    <Modal
      onClose={onClose}
      closeOnEscape
      manageFocus
      padded
      labelledBy="change-folder-title"
      panelClassName="w-[30rem] max-w-[92vw] rounded-lg border border-border bg-bg shadow-xl p-5 space-y-3"
    >
      <h2 id="change-folder-title" className="font-medium">
        Change the folder of “{workspace.name}”
      </h2>
      <p className="text-xs text-muted">
        For a folder that moved: another disk, a new name, or another machine after a restore. The
        workspace keeps its links, canvases and artifacts. Nothing is copied: give the folder where
        its files are now.
      </p>
      <label className="block text-sm">
        <span className="text-muted">Folder path</span>
        <input
          className="mt-1 w-full bg-surface border border-border rounded px-2 py-1.5 text-sm outline-none focus:border-accent font-mono"
          value={path}
          onChange={(e) => setPath(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && path.trim() && !busy) void save();
          }}
          placeholder="~/Documents/notes"
          autoFocus
        />
      </label>
      {error && <p className="text-sm text-red-500">{error}</p>}
      <div className="flex justify-end gap-2 pt-1">
        <button
          className="px-3 py-1.5 rounded border border-border text-sm hover:bg-surface"
          onClick={onClose}
          disabled={busy}
        >
          Cancel
        </button>
        <button
          className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-accent text-white text-sm disabled:opacity-50"
          onClick={() => void save()}
          disabled={busy || !path.trim()}
        >
          {busy && <Loader2 size={14} className="animate-spin" />}
          Change folder
        </button>
      </div>
    </Modal>
  );
}

function ChangeFolderButton({ workspace }: { workspace: Workspace }) {
  const [open, setOpen] = useState(false);
  return (
    <>
      <button
        className={ICON_BUTTON}
        aria-label="Change folder"
        data-tooltip="Change folder… (the folder moved)"
        onClick={() => setOpen(true)}
      >
        <FolderInput size={13} />
      </button>
      {open && <ChangeFolderDialog workspace={workspace} onClose={() => setOpen(false)} />}
    </>
  );
}

/**
 * A workspace bar's folder buttons: copy its path, open it in VS Code and, for
 * a folder the user attached, point it at the folder's new place.
 */
export function WorkspaceFolderButtons({
  area,
  rootPath,
  onError,
}: {
  area: Workspace;
  rootPath: string | null;
  onError: (msg: string | null) => void;
}) {
  const { copied, copy } = useCopyLocalPath(area.id, onError);
  return (
    <>
      <button
        className={ICON_BUTTON}
        aria-label="Copy local path"
        data-tooltip={copied ? "Copied!" : "Copy local folder path"}
        onClick={() => void copy()}
      >
        {copied ? (
          <ClipboardCheck size={13} className="text-emerald-500" />
        ) : (
          <ClipboardCopy size={13} />
        )}
      </button>
      {rootPath && !area.folder_missing && (
        <OpenInVSCode path={rootPath} label="Open folder in VS Code" size={13} />
      )}
      {area.path && <ChangeFolderButton workspace={area} />}
    </>
  );
}

/** Above an attached workspace whose folder isn't on this machine (moved, or a restore). */
export function MissingFolderBanner({ workspace }: { workspace: Workspace }) {
  const [open, setOpen] = useState(false);
  if (!workspace.folder_missing) return null;
  return (
    <div
      role="status"
      className="flex items-center gap-2 px-4 py-2 border-b border-amber-500/40 bg-amber-500/10 text-sm"
    >
      <TriangleAlert size={14} className="shrink-0 text-amber-500" />
      <span className="min-w-0 flex-1 truncate">
        This workspace's folder isn't on this machine:{" "}
        <span className="font-mono" data-tooltip={attachedFolder(workspace)}>
          {attachedFolder(workspace)}
        </span>
      </span>
      <button
        className="shrink-0 px-2.5 py-1 rounded border border-border hover:bg-surface text-xs"
        onClick={() => setOpen(true)}
      >
        Change folder…
      </button>
      {open && <ChangeFolderDialog workspace={workspace} onClose={() => setOpen(false)} />}
    </div>
  );
}

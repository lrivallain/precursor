import { useEffect, useMemo, useState } from "react";
import { FolderInput } from "lucide-react";
import { call } from "../lib/apiClient";
import {
  defaultMoveName,
  folderOptions,
  joinTarget,
  moveTargets,
  moveToWorkspace,
} from "../lib/moveToWorkspace";
import { useBusyAction } from "../lib/useBusyAction";
import { clearResolvedPaths } from "../lib/workspaceRedirects";
import type { FileMoveResult } from "../lib/generated/apiTypes";
import type { Workspace, WorkspaceFileNode } from "../lib/types";
import type { ContextMenuItem } from "./ContextMenu";
import { Select } from "./Select";

/** The "Move to workspace…" entry of a Files row's context menu. */
export function moveToWorkspaceItem(onSelect: () => void): ContextMenuItem {
  return { label: "Move to workspace…", icon: FolderInput, onSelect };
}

const FIELD = "w-full rounded border border-border bg-surface px-2 py-1.5 text-sm";
const BUTTON = "px-3 py-1.5 rounded text-sm";

/**
 * Move a file or folder to another workspace. It's a move: the source goes,
 * and links to it (messages, canvases, tool-call chips) follow it there.
 */
export function MoveToWorkspaceDialog({
  fromId,
  node,
  onClose,
  onMoved,
}: {
  fromId: number;
  node: WorkspaceFileNode;
  onClose: () => void;
  onMoved: (result: FileMoveResult) => void;
}) {
  const [targets, setTargets] = useState<Workspace[]>([]);
  const [targetId, setTargetId] = useState("");
  const [folders, setFolders] = useState<WorkspaceFileNode[]>([]);
  const [folder, setFolder] = useState("");
  const [name, setName] = useState(() => defaultMoveName(node));
  const action = useBusyAction();

  useEffect(() => {
    void action.run(async () => {
      const list = moveTargets((await call("GET /api/workspaces")) as Workspace[], fromId);
      setTargets(list);
      setTargetId((id) => id || (list[0] ? String(list[0].id) : ""));
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [fromId]);

  useEffect(() => {
    setFolder("");
    setFolders([]);
    if (!targetId) return;
    let live = true;
    call("GET /api/workspaces/{workspace_id}/files", { path: { workspace_id: Number(targetId) } })
      .then((files) => live && setFolders(files))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [targetId]);

  const target = joinTarget(folder, name);
  const options = useMemo(() => folderOptions(folders), [folders]);
  const submit = () =>
    target &&
    void action.run(async () => {
      const result = await moveToWorkspace(fromId, node.path, Number(targetId), target);
      clearResolvedPaths();
      onMoved(result);
      onClose();
    });

  return (
    <div
      className="fixed inset-0 z-[80] bg-black/50 flex items-center justify-center p-4"
      onMouseDown={(e) => e.target === e.currentTarget && onClose()}
      onKeyDown={(e) => e.key === "Escape" && onClose()}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="move-to-workspace-title"
        className="w-[min(520px,100%)] rounded-lg border border-border bg-bg shadow-xl"
      >
        <h2 id="move-to-workspace-title" className="border-b border-border px-4 py-3 text-sm font-semibold">
          Move “{node.display_name ?? node.name}” to another workspace
        </h2>
        <div className="space-y-3 px-4 py-3 text-sm">
          {targets.length === 0 && !action.busy ? (
            <p className="text-muted">No other workspace to move it to.</p>
          ) : (
            <>
              <Select
                ariaLabel="Target workspace"
                value={targetId}
                onChange={setTargetId}
                options={targets.map((w) => ({ value: String(w.id), label: w.name }))}
                fullWidth
              />
              <Select ariaLabel="Target folder" value={folder} onChange={setFolder} options={options} fullWidth />
              <input
                aria-label="Name at the target"
                className={FIELD}
                value={name}
                onChange={(e) => setName(e.target.value)}
                onKeyDown={(e) => e.key === "Enter" && submit()}
              />
            </>
          )}
          <p className="text-xs text-muted">
            Links to it in conversations, canvases and tool calls follow it to its new place.
          </p>
          {action.error && <p className="text-xs text-red-500">{action.error}</p>}
        </div>
        <div className="flex justify-end gap-2 border-t border-border px-4 py-3">
          <button type="button" className={`${BUTTON} border border-border hover:bg-surface`} onClick={onClose}>
            Cancel
          </button>
          <button
            type="button"
            className={`${BUTTON} bg-accent text-white disabled:opacity-40`}
            disabled={!target || !targetId || action.busy}
            onClick={submit}
          >
            Move
          </button>
        </div>
      </div>
    </div>
  );
}

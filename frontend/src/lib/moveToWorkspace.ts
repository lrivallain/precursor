// Moving a file or folder to another workspace (issue #557): the pure parts of
// the dialog, and the calls behind it. The backend follows everything that
// pointed at the old place (services/workspace_move.py).

import { call } from "./apiClient";
import type { SelectOption } from "../components/Select";
import type { Workspace, WorkspaceFileNode } from "./types";

/** Workspaces a file can move to: not where it is, not the Canvas or definitions one. */
export function moveTargets(workspaces: readonly Workspace[], fromId: number): Workspace[] {
  return workspaces.filter((w) => w.id !== fromId && !w.hosts_canvases && !w.hosts_definitions);
}

/** The folders of a target workspace, its root first. */
export function folderOptions(files: readonly WorkspaceFileNode[]): SelectOption[] {
  const dirs = files.filter((f) => f.type === "dir").map((f) => f.path).sort();
  return [{ value: "", label: "/ (root)" }, ...dirs.map((d) => ({ value: d, label: `/${d}` }))];
}

/**
 * What the moved item is called at the target. A canvas folder is named after
 * a conversation id; it takes its display name instead (#556).
 */
export function defaultMoveName(node: Pick<WorkspaceFileNode, "name" | "display_name">): string {
  const shown = (node.display_name ?? "").replace(/[/\\]+/g, "-").replace(/^\.+/, "").trim();
  return shown || node.name;
}

/** The target path from a folder and a name; null when the name is unusable. */
export function joinTarget(folder: string, name: string): string | null {
  const cleaned = name.trim();
  if (!cleaned || cleaned.includes("/") || cleaned === "." || cleaned === "..") return null;
  const dir = folder.replace(/^\/+|\/+$/g, "");
  return dir ? `${dir}/${cleaned}` : cleaned;
}

export function moveToWorkspace(fromId: number, path: string, toId: number, targetPath: string) {
  return call("POST /api/workspaces/{workspace_id}/move", {
    path: { workspace_id: fromId },
    body: { path, target_workspace_id: toId, target_path: targetPath },
  });
}

import { useCallback, useRef, useState } from "react";
import { api } from "../lib/api";
import type { GitStatus, WorkspaceFileNode } from "../lib/types";

/**
 * A workspace's file tree and git status. Refreshes may overlap (each tool call
 * of the discussion starts one), so only the latest one's answer is kept, and a
 * status set directly (a fetch, a resolve) outranks any refresh still in flight.
 */
export function useWorkspaceTree(workspaceId: number, local: boolean) {
  const [loadedFiles, setFiles] = useState<WorkspaceFileNode[] | null>(null);
  const [status, setStatusState] = useState<GitStatus | null>(null);
  const filesRequest = useRef(0);
  const statusRequest = useRef(0);

  const setStatus = useCallback((next: GitStatus | null) => {
    statusRequest.current++;
    setStatusState(next);
  }, []);

  // Resolves with this call's own list, even when a newer refresh wins the state.
  const refreshFiles = useCallback(async () => {
    const id = ++filesRequest.current;
    const list = await api.workspaces.listFiles(workspaceId);
    if (id === filesRequest.current) setFiles(list);
    return list;
  }, [workspaceId]);

  const refreshStatus = useCallback(async () => {
    const id = ++statusRequest.current;
    let next: GitStatus | null = null;
    if (!local) {
      try {
        next = await api.workspaces.gitStatus(workspaceId);
      } catch {
        next = null;
      }
    }
    if (id === statusRequest.current) setStatusState(next);
  }, [workspaceId, local]);

  return { loadedFiles, status, setStatus, refreshFiles, refreshStatus };
}

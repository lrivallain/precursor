import { api } from "../lib/api";
import { removeWorkspaceMessage } from "../lib/newWorkspace";
import type { Workspace } from "../lib/types";
import { useConfirm } from "./ConfirmDialog";

/** Remove a workspace after a typed confirmation; an attached folder stays on disk. */
export function useRemoveWorkspace(
  area: Workspace,
  onDeleted: () => void,
  onError: (msg: string | null) => void,
): () => Promise<void> {
  const confirmAction = useConfirm();
  return async () => {
    const ok = await confirmAction({
      message: removeWorkspaceMessage(area),
      confirmLabel: "Remove workspace",
      variant: "danger",
      requireText: area.name,
    });
    if (!ok) return;
    try {
      await api.workspaces.remove(area.id);
      onDeleted();
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    }
  };
}

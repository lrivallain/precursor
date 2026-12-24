import { api } from "../lib/api";
import { useFlash } from "../lib/useFlash";

/** Copy a workspace's folder path on this computer; `copied` flashes on success. */
export function useCopyLocalPath(workspaceId: number, onError: (msg: string | null) => void) {
  const [copied, flash] = useFlash<true>(1500);
  async function copy(): Promise<void> {
    onError(null);
    try {
      const { path } = await api.workspaces.localPath(workspaceId);
      await navigator.clipboard.writeText(path);
      flash(true);
    } catch (e) {
      onError(e instanceof Error ? e.message : String(e));
    }
  }
  return { copied: copied !== null, copy };
}

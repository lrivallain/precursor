import { call, httpError } from "./apiClient";
import { canvasRawUrl, type CanvasRef } from "./canvas";
import { movedNotice, resolveWorkspacePath } from "./workspaceRedirects";

/** A canvas's source text, fresh from disk (`version` busts the HTTP cache). */
export async function fetchCanvasSource(
  ref: Pick<CanvasRef, "slug" | "path">,
  version: number,
): Promise<string> {
  const res = await fetch(canvasRawUrl(ref, version));
  if (!res.ok) throw await httpError(res);
  return res.text();
}

/**
 * Save a canvas's source where it was found. When its workspace isn't known
 * (the lookup failed), ask where the path is now rather than guess.
 */
export async function saveCanvasSource(
  ref: Pick<CanvasRef, "slug" | "path" | "workspaceId">,
  content: string,
): Promise<void> {
  let { workspaceId: id, path } = ref;
  if (id == null) {
    const found = await resolveWorkspacePath(ref.slug, ref.path);
    if (found.status === "missing" || found.workspace_id == null) {
      throw new Error(`Can't save ${ref.path}: ${movedNotice(found)}`);
    }
    [id, path] = [found.workspace_id, found.path];
  }
  await call("PUT /api/workspaces/{workspace_id}/file", {
    path: { workspace_id: id },
    query: { path },
    body: { content },
  });
}

/** Name a canvas folder in the Files tree; `null` goes back to its conversation's title. */
export async function setCanvasFolderName(folder: string, name: string | null): Promise<void> {
  await call("PUT /api/canvas/folders/{folder}/name", { path: { folder }, body: { name } });
}
